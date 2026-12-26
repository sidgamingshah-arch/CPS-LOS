import { type ReactNode, useEffect, useRef, useState } from "react";
import { PolicyField, policyMissing, useFormPolicy } from "../policy-field";
import { term } from "../nomenclature";
import { BranchPicker } from "../org-branch";
import { counterparty, documents, fmt, initiation, OWNERSHIP_REASONS, type PendingTransfer, profileSuggestions, sourceIngest } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, CodeSelect, type Col, DataTable, DatePicker, DegradedNotice, DeterministicBadge,
  ErrorState, Field, GateButton, GovFlow, HumanBadge, humanize, InfoDot, KeyValue, Modal, MultiFileInput,
  LoadingState, type MultiFileStatus, NavLink, Notice, PageHeader, Panel, Progress, ProvenanceBadge, QuickCreate, RefusalNotice,
  reloadCounterparties, RequireCounterparty, Select, SimChip, SourceBadge, StatusChip, TableScroll, Tabs, Unchanged,
  useAction, useAsync, useCounterparties, useCounterparty, useDeals, useFocus, ValueView, formatScalar, humanizeKey, plainText,
} from "../ui";
import { useCodes } from "../code-values";
import { sameActor, sodReason } from "../authz";
import CounterpartyExternalRatings from "./CounterpartyExternalRatings";
import ExternalDataPanel from "./ExternalDataPanel";
import IndividualsPanel from "./IndividualsPanel";
import { useKycPeopleReadiness } from "./KycPeopleReadiness";
import CounterpartyLifecycle from "./CounterpartyLifecycle";
import { isRmRole, sizeLabel, useOnboardingJurisdictions, useRmDirectory } from "./onboarding-shared";
import { GapReportCard, IntegrityCell, useIntegrity } from "./doc-integrity";

// The declared ownership graph the UBO editor edits. Shape mirrors the backend resolve contract:
// a flat node list + directed parent→child ownership edges. The graph is whatever a human declares
// — not pulled from any registry and not AI-generated; the backend runs a deterministic roll-up.
type UboNode = { key: string; name: string; type: "ROOT" | "ENTITY" | "PERSON"; country: string; confidence: number };
type UboEdge = { parent: string; child: string; ownershipPct: number };

// A SAMPLE ownership structure that pre-fills the editor — a placeholder to edit, NOT real data.
const SAMPLE_UBO_NODES: UboNode[] = [
  { key: "ROOT", name: "(this counterparty)", type: "ROOT", country: "IN", confidence: 1.0 },
  { key: "HOLDCO", name: "Holding Co", type: "ENTITY", country: "IN", confidence: 1.0 },
  { key: "P1", name: "Promoter One", type: "PERSON", country: "IN", confidence: 0.95 },
  { key: "P2", name: "Promoter Two", type: "PERSON", country: "AE", confidence: 0.7 },
];
const SAMPLE_UBO_EDGES: UboEdge[] = [
  { parent: "HOLDCO", child: "ROOT", ownershipPct: 0.8 },
  { parent: "P1", child: "HOLDCO", ownershipPct: 0.6 },
  { parent: "P1", child: "ROOT", ownershipPct: 0.1 },
  { parent: "P2", child: "HOLDCO", ownershipPct: 0.4 },
];

/** RISK_FLAG recordKey -> the typed boolean field on the create request (the historical 6). */
const KNOWN_FLAG_FIELD: Record<string, string> = {
  PEP: "pep", ADVERSE_MEDIA: "adverseMedia", HIGH_RISK_JURISDICTION: "highRiskJurisdiction",
  COMPLEX_OWNERSHIP: "complexOwnership", LISTED_ENTITY: "listedEntity", REGULATED_FI: "regulatedFi",
};
/** Fallback catalogue mirroring the seeded RISK_FLAG master, used if the fetch is empty. */
const FALLBACK_FLAGS = [
  { recordKey: "PEP", payload: { label: "Politically Exposed Person", cddImpact: "ENHANCED", defaultSeverity: "HIGH" } },
  { recordKey: "ADVERSE_MEDIA", payload: { label: "Adverse Media", cddImpact: "ENHANCED", defaultSeverity: "MEDIUM" } },
  { recordKey: "HIGH_RISK_JURISDICTION", payload: { label: "High-Risk Jurisdiction", cddImpact: "ENHANCED", defaultSeverity: "HIGH" } },
  { recordKey: "COMPLEX_OWNERSHIP", payload: { label: "Complex Ownership", cddImpact: "ENHANCED" } },
  { recordKey: "LISTED_ENTITY", payload: { label: "Listed Entity", cddImpact: "SIMPLIFIED" } },
  { recordKey: "REGULATED_FI", payload: { label: "Regulated Financial Institution", cddImpact: "SIMPLIFIED" } },
];

/** Plain-English "what does this flag do" line for the tooltip / impact hint. Honest about which
 *  effect is wired to THIS master (screening) vs authored elsewhere (CDD tiering = CDD_TIERS pack). */
function flagImpact(p: any): string {
  const screen = p?.defaultSeverity
    ? `Screening: raises a ${p.defaultSeverity} advisory hit (configurable here in the RISK_FLAG master). `
    : "No screening hit. ";
  const cdd = p?.cddImpact === "ENHANCED" ? "CDD: contributes to Enhanced CDD via the jurisdiction's CDD_TIERS pack."
    : p?.cddImpact === "SIMPLIFIED" ? "CDD: Simplified-CDD eligible per the CDD_TIERS pack."
    : "No CDD-tier impact.";
  return `${screen}${cdd} Never moves the authoritative rating, pricing or CDD figure of record.`;
}

/** A counterparty is prospect-stage until a named human promotes it to an obligor. */
function isProspect(c: any): boolean {
  return c?.recordType === "PROSPECT" || c?.lifecycleStatus === "DRAFT";
}

/**
 * Read an advisory field from a doc-intel suggestion. The extractor may surface a value
 * either as a top-level property or inside a `fields` map keyed by the profile field name;
 * we look in both (fields map wins) and treat "" / null as "not returned". Advisory only —
 * every consumer still human-confirms and nothing is auto-committed.
 */
function extractField(s: any, key: string): any {
  if (!s) return undefined;
  const fromFields = s.fields && typeof s.fields === "object" ? s.fields[key] : undefined;
  const raw = fromFields ?? s[key];
  // The extractor states each field as {value, confidence, sourceLine}; the value is what the form takes.
  const v = raw && typeof raw === "object" && !Array.isArray(raw) && "value" in raw ? raw.value : raw;
  return v === "" || v == null ? undefined : v;
}
/**
 * A document's date as the ISO date the profile stores ("14 March 2011", "14/03/2011", "2011-03-14" → "2011-03-14");
 * null when it does not read as a real calendar date — never a guessed one.
 */
const MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];
function toIsoDate(v: any): string | null {
  if (v == null) return null;
  const t = String(v).trim();
  const iso = (y: number, m: number, d: number) => {
    const dt = new Date(Date.UTC(y, m - 1, d));
    return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d
      ? `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}` : null;
  };
  let m = /^(\d{4})-(\d{2})-(\d{2})/.exec(t);
  if (m) return iso(+m[1], +m[2], +m[3]);
  m = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$/.exec(t);          // day first, as Indian documents print it
  if (m) return iso(+m[3], +m[2], +m[1]);
  m = /^(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?,?\s+(\d{4})$/.exec(t);
  if (m) { const mi = MONTHS.findIndex((x) => x.startsWith(m![2].toLowerCase().slice(0, 3))); return mi >= 0 ? iso(+m[3], mi + 1, +m[1]) : null; }
  return null;
}
/** An identity field the form holds as text (never an object, whatever shape the extractor used). */
const extractText = (s: any, key: string): string => {
  const v = extractField(s, key);
  return v == null || typeof v === "object" ? "" : String(v).trim();
};

/** Normalise the extractor's directors[] (array of strings or {name,designation,din}) to a name list of objects. */
function extractDirectors(s: any): { name: string; designation?: string; din?: string }[] {
  const raw = extractField(s, "directors");
  if (!Array.isArray(raw)) return [];
  return raw
    .map((d: any) => (typeof d === "string" ? { name: d } : (d && typeof d === "object" ? d : null)))
    .filter((d: any): d is { name: string; designation?: string; din?: string } => !!d && !!String(d.name || "").trim())
    .map((d: any) => ({ name: String(d.name).trim(), designation: d.designation, din: d.din }));
}

/** Treat null / "" / an empty array as "not returned" so the first NON-empty value wins on merge. */
function suggEmpty(v: any): boolean {
  return v == null || v === "" || (Array.isArray(v) && v.length === 0);
}

/**
 * Merge several advisory doc-extraction suggestions into one, FIRST-NON-EMPTY-WINS across files
 * (both the top-level properties and the nested `fields` map are merged). The merged object is
 * then fed through each screen's EXISTING single-suggestion apply logic, so the "never clobber a
 * value the human already typed" rule in those handlers is preserved unchanged. `contentDerived`
 * is true if ANY file yielded recognised content.
 */
function mergeSuggestions(suggestions: any[]): any {
  const merged: any = { fields: {} };
  const setIfEmpty = (obj: Record<string, any>, k: string, v: any) => {
    if (suggEmpty(v)) return;
    if (suggEmpty(obj[k])) obj[k] = v;
  };
  for (const s of suggestions) {
    if (!s || typeof s !== "object") continue;
    for (const [k, v] of Object.entries(s)) {
      if (k === "fields") continue;
      setIfEmpty(merged, k, v);
    }
    const f = s.fields && typeof s.fields === "object" ? s.fields : {};
    for (const [k, v] of Object.entries(f)) setIfEmpty(merged.fields, k, v);
    if (s.contentDerived) merged.contentDerived = true;
  }
  return merged;
}

/* ============================================================================
   Extended borrower profile — a deep KYB profile edited across seven tabs. The
   profile itself is a flat, all-optional BorrowerProfileData object; the backend
   returns a DETERMINISTIC ProfileCompleteness alongside it that gates CDD sign-off
   (no AI in this path). Child records (addresses / key persons / shareholding /
   associates / facilities / ratings) reuse the exact .ubo-edit table idiom.
   ============================================================================ */

// The seven extended-profile tabs, in order. Keys match ProfileCompleteness.tabs[].key.
export const PROFILE_TAB_DEFS: { key: string; label: string }[] = [
  { key: "constitution", label: "Constitution" },
  { key: "addresses", label: "Addresses & Contact" },
  { key: "business", label: "Business" },
  { key: "management", label: "Management" },
  { key: "ownership", label: "Ownership & Group" },
  { key: "banking", label: "Banking & Credit" },
  { key: "compliance", label: "Compliance" },
];

/**
 * The known profile field keys per tab — the single source of truth shared by (a) the
 * policy-aware profile renderer below and (b) the Borrower Profile Policy editor
 * (`BorrowerProfilePolicy.tsx`). Keys MUST match the field keys the profile tabs edit
 * (scalars, boolean flags, and the child-record collection keys). Labels are for the
 * policy editor's grid. Kept here so the two screens can never drift apart.
 */
export const PROFILE_POLICY_FIELDS: Record<string, { key: string; label: string }[]> = {
  constitution: [
    { key: "incorporationDate", label: "Incorporation date" },
    { key: "commencementDate", label: "Commencement date" },
    { key: "registrationAuthority", label: "Registration authority" },
    { key: "placeOfIncorporation", label: "Place of incorporation" },
    { key: "ownershipType", label: "Ownership type" },
    { key: "listingStatus", label: "Listing status" },
    { key: "stockExchange", label: "Stock exchange" },
    { key: "stockTicker", label: "Stock ticker" },
    { key: "marketCap", label: "Market cap" },
    { key: "employeeCount", label: "Employee count" },
    { key: "tan", label: "TAN" },
    { key: "iec", label: "IEC" },
    { key: "udyamRegistration", label: "Udyam registration" },
    { key: "dunsNumber", label: "DUNS number" },
    { key: "epfNumber", label: "EPF number" },
    { key: "esicNumber", label: "ESIC number" },
    { key: "swiftBic", label: "SWIFT / BIC" },
    { key: "regulatoryLicenceNo", label: "Regulatory licence no" },
  ],
  addresses: [
    { key: "phone", label: "Phone" },
    { key: "email", label: "Email" },
    { key: "website", label: "Website" },
    { key: "addresses", label: "Addresses (table)" },
  ],
  business: [
    { key: "industryCodeType", label: "Industry code type" },
    { key: "industryCode", label: "Industry code" },
    { key: "natureOfBusiness", label: "Nature of business" },
    { key: "productsServices", label: "Products / services" },
    { key: "yearsInBusiness", label: "Years in business" },
    { key: "installedCapacity", label: "Installed capacity" },
    { key: "capacityUtilisationPct", label: "Capacity utilisation %" },
    { key: "exportPct", label: "Export %" },
    { key: "keyCustomers", label: "Key customers" },
    { key: "keySuppliers", label: "Key suppliers" },
  ],
  management: [
    { key: "keyPersons", label: "Key persons (table)" },
    { key: "statutoryAuditorName", label: "Statutory auditor name" },
    { key: "auditorFirm", label: "Auditor firm" },
    { key: "auditorSince", label: "Auditor since" },
    { key: "auditQualificationNote", label: "Audit qualification note" },
    { key: "lastAuditQualified", label: "Last audit qualified" },
  ],
  ownership: [
    { key: "shareholding", label: "Shareholding (table)" },
    { key: "associates", label: "Associates & group (table)" },
  ],
  banking: [
    { key: "bankingArrangement", label: "Banking arrangement" },
    { key: "leadBank", label: "Lead bank" },
    { key: "dealingSince", label: "Dealing since" },
    { key: "accountConductSummary", label: "Account conduct summary" },
    { key: "existingFacilities", label: "Existing facilities (table)" },
    { key: "bureauName", label: "Bureau name" },
    { key: "bureauScore", label: "Bureau score" },
    { key: "bureauReportDate", label: "Bureau report date" },
    { key: "defaulterStatus", label: "Defaulter status" },
    { key: "externalRatings", label: "External ratings (table)" },
    { key: "pendingLitigation", label: "Pending litigation" },
    { key: "willfulDefaulter", label: "Wilful defaulter" },
    { key: "crilcReported", label: "CRILC reported" },
    { key: "statutoryDuesDefault", label: "Statutory dues default" },
  ],
  compliance: [
    { key: "fatcaStatus", label: "FATCA status" },
    { key: "crsStatus", label: "CRS status" },
    { key: "taxResidencyCountry", label: "Tax residency country" },
    { key: "msmeCategory", label: "MSME category" },
    { key: "prioritySectorCategory", label: "Priority-sector category" },
    { key: "customerRiskCategory", label: "Customer risk category" },
    { key: "prioritySector", label: "Priority sector" },
    { key: "relatedPartyLending", label: "Related-party lending" },
  ],
};

// A compact, editable child-record table — the exact .ubo-edit + .iconbtn + .scroll-x
// idiom the UBO structured editor uses. "+ Add" appends a blank row; ✕ removes one.
// `code` renders a config-master-backed CodeSelect (deterministic dropdown); `date`
// renders the calendar DatePicker. Both keep the stored value as the raw code / ISO string.
type CellKind = "text" | "number" | "date" | "select" | "code" | "bool";
type CellSpec = { key: string; header: string; kind?: CellKind; options?: string[]; domain?: string };

function RecordTable({ rows, specs, onAdd, onPatch, onRemove, addLabel }: {
  rows: any[];
  specs: CellSpec[];
  onAdd: () => void;
  onPatch: (index: number, patch: Record<string, unknown>) => void;
  onRemove: (index: number) => void;
  addLabel: string;
}) {
  return (
    <>
      <TableScroll>
        {/* ui-contract: allow raw-table — child-record grid editor (contract §8.1 a) */}
        <table className="ubo-edit">
          <thead>
            <tr>
              {specs.map((s) => <th key={s.key} className={s.kind === "number" ? "num" : undefined}>{s.header}</th>)}
              <th aria-label="remove" />
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {specs.map((s) => {
                  const v = r?.[s.key];
                  const set = (val: unknown) => onPatch(i, { [s.key]: val });
                  return (
                    <td key={s.key} className={s.kind === "number" ? "num" : undefined}>
                      {s.kind === "number" ? (
                        <input type="number" value={v ?? ""}
                          onChange={(e) => set(e.target.value === "" ? undefined : Number(e.target.value))} />
                      ) : s.kind === "code" ? (
                        <CodeSelect domain={s.domain || ""} value={v ?? ""} onChange={(val) => set(val || undefined)} placeholder="—" />
                      ) : s.kind === "date" ? (
                        <DatePicker value={v ?? ""} onChange={(val) => set(val || undefined)} placeholder="—" />
                      ) : s.kind === "bool" ? (
                        <span className="ask-check"><input type="checkbox" aria-label={s.header} checked={!!v} onChange={(e) => set(e.target.checked)} /></span>
                      ) : s.kind === "select" ? (
                        <Select value={v ?? ""} onChange={(val) => set(val || undefined)} placeholder="—"
                          options={s.options || []} />
                      ) : (
                        <input value={v ?? ""} onChange={(e) => set(e.target.value)} />
                      )}
                    </td>
                  );
                })}
                <td>
                  <Button kind="subtle" size="sm" className="iconbtn" ariaLabel="Remove row" onClick={() => onRemove(i)}>✕</Button>
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr><td colSpan={specs.length + 1} className="muted">None yet — use “{addLabel}”.</td></tr>
            )}
          </tbody>
        </table>
      </TableScroll>
      <Button kind="subtle" onClick={onAdd}>{addLabel}</Button>
    </>
  );
}

// A tab label that reflects mandatory/complete state from ProfileCompleteness:
// complete → green ✓, mandatory-but-incomplete → amber ●, else the plain label.
function ProfileTabLabel({ base, t }: { base: string; t?: any }) {
  if (!t) return <>{base}</>;
  if (t.complete) return <>{base} <span aria-label="complete">✓</span></>;
  if (t.mandatory) return <>{base} <span aria-label="mandatory, incomplete">●</span></>;
  return <>{base}</>;
}

// The deterministic completeness meter shown atop every extended-profile tab.
function ProfileMeter({ completeness }: { completeness: any }) {
  if (!completeness) return null;
  const pct = Math.max(0, Math.min(100, Math.round(completeness.overallPct ?? 0)));
  const tone = pct >= 100 ? "ok" : pct >= 60 ? "warn" : "bad";
  return (
    <Panel title="Profile completeness"
      right={<span className="btnrow">
        <DeterministicBadge label="DETERMINISTIC" />
        {completeness.signOffBlocked
          ? <StatusChip status="BLOCKED" label="SIGN-OFF BLOCKED" tone="warn" />
          : <StatusChip status="READY" label="SIGN-OFF READY" tone="ok" />}
      </span>}>
      {completeness.basis && <div className="sub">{completeness.basis}</div>}
      <div className="mt-8"><Progress value={pct} max={100} tone={tone} label={`Overall ${pct}%`} /></div>
      <div className="prov-chips mt-8">
        {(completeness.tabs || []).map((t: any) => {
          const done = !!t.complete;
          const mandIncomplete = !done && !!t.mandatory;
          return (
            <span key={t.key} className="row gap-6">
              <StatusChip tone={done ? "ok" : mandIncomplete ? "warn" : "neutral"}
                title={`${t.label}${t.mandatory ? " (mandatory)" : ""} · ${t.filled}/${t.required} filled`}
                label={`${done ? "✓" : mandIncomplete ? "●" : "○"} ${t.label}${t.mandatory ? " *" : ""} ${t.filled}/${t.required}`} />
              {(t.missing || []).length > 0 && <InfoDot text={`Missing: ${(t.missing || []).join(", ")}`} />}
            </span>
          );
        })}
      </div>
    </Panel>
  );
}

/* ============================================================================
   UBO ownership graph — a genuinely visual, DETERMINISTIC rendering of the graph
   the backend computed (uboGraph: nodes + edges). Nodes are laid out in layers by
   ownership depth from the ROOT (BFS along child→parent/owner links; DAG-safe), with
   the ROOT at the bottom and its owners stacked above. Edges carry the layer ownership
   fraction (shown as a %); PERSON nodes show their computed effective ownership; the
   server's own UBO and REVIEW flags are highlighted (the UBO threshold lives in the CDD
   rule pack, so the browser never derives a classification of its own). No AI, no
   mutation — this renders exactly what the deterministic roll-up returned.
   ============================================================================ */
type UboThresholdView = { fraction?: number | null; pct?: number | null; source?: string | null; jurisdiction?: string | null };
/** The threshold the STORED flags were classified at — the last resolve's own record (counterparty graph read). */
type UboClassificationView = UboThresholdView & {
  at?: string | null; basis?: string | null; changed?: boolean | null; note?: string | null;
};

const pctOf = (t?: UboThresholdView): number | null => {
  const pct = typeof t?.pct === "number" ? t.pct : typeof t?.fraction === "number" ? t.fraction * 100 : null;
  return pct == null || !Number.isFinite(pct) ? null : pct;
};
const pctText = (pct: number) => (pct % 1 === 0 ? pct.toFixed(0) : pct.toFixed(2).replace(/0+$/, ""));
const sourceText = (source?: string | null) => source === "CDD_TIERS" ? "CDD_TIERS pack"
  : source === "BUILT_IN" ? "BUILT-IN default (the CDD pack was unreachable or stated no usable value)"
    : source ? source : "source not stated";

/** "UBO threshold in force now 10% · CDD_TIERS pack (IN-RBI)", or "threshold not stated" when the API states none. */
function uboThresholdText(t?: UboThresholdView): string {
  const pct = pctOf(t);
  if (pct == null) return "UBO threshold not stated by the API";
  return `UBO threshold in force now ${pctText(pct)}% · ${sourceText(t?.source)}${t?.jurisdiction ? ` (${t.jurisdiction})` : ""}`;
}

/**
 * What the stored UBO flags were classified at. The threshold in force NOW (above) is not necessarily the
 * one they were classified at: a pack change since the last resolve does not re-classify them. Read from the
 * graph's classified* fields (the last UBO_RESOLVED event); a resolve that recorded no threshold says the flags
 * may predate a threshold change, with the resolve time; a service that predates the fields says so.
 */
function uboClassificationText(c?: UboClassificationView): string {
  const at = c?.at ? ` at the resolve of ${fmt.dateTime(c.at)}` : "";
  if (c?.basis === "RESOLVE_EVENT") {
    const pct = pctOf(c);
    if (pct == null) return `Flags classified${at} — threshold not stated`;
    return `Flags classified at ${pctText(pct)}% · ${sourceText(c.source)}${c.jurisdiction ? ` (${c.jurisdiction})` : ""}${at}`;
  }
  if (c?.basis === "RESOLVE_EVENT_NO_THRESHOLD") {
    return `Flags classified${at}; that resolve recorded no threshold — they may predate a threshold change`;
  }
  if (c?.basis === "NO_RESOLVE_EVENT") return "Flags carry no resolve record — the threshold they were classified at is not stated; they may predate a threshold change";
  if (c?.basis === "NOT_RESOLVED") return "No resolve yet — no flag has been classified";
  return "The threshold the flags were classified at is not stated by the API — they may predate a threshold change";
}

function UboGraphView({ nodes, edges, threshold, classification }: {
  nodes: any[]; edges: any[]; threshold?: UboThresholdView; classification?: UboClassificationView;
}) {
  if (!nodes || nodes.length === 0) return null;

  const byKey = new Map<string, any>(nodes.map((n) => [n.nodeKey, n]));
  const root = nodes.find((n) => n.nodeType === "ROOT") ?? nodes[0];

  // BFS depth from ROOT following child→parent (owner) links; a node reached via
  // several paths keeps its shortest depth (DAG-safe, no infinite loop, no crash).
  const depth = new Map<string, number>();
  depth.set(root.nodeKey, 0);
  const queue: string[] = [root.nodeKey];
  while (queue.length) {
    const cur = queue.shift() as string;
    const d = depth.get(cur) as number;
    for (const e of edges) {
      if (e.childKey === cur && byKey.has(e.parentKey) && !depth.has(e.parentKey)) {
        depth.set(e.parentKey, d + 1);
        queue.push(e.parentKey);
      }
    }
  }
  // Any node not reachable from ROOT gets stacked above the top layer (never overlaps).
  let maxD = 0;
  depth.forEach((v) => { if (v > maxD) maxD = v; });
  for (const n of nodes) if (!depth.has(n.nodeKey)) { maxD += 1; depth.set(n.nodeKey, maxD); }
  maxD = 0;
  depth.forEach((v) => { if (v > maxD) maxD = v; });

  // rows: 0 = top (deepest / ultimate owners); maxD = bottom (ROOT).
  const rows: string[][] = Array.from({ length: maxD + 1 }, () => []);
  for (const n of nodes) rows[maxD - (depth.get(n.nodeKey) as number)].push(n.nodeKey);

  const boxW = 156, boxH = 68, gapX = 34, rowH = 130, padX = 28, padY = 26;
  const cols = Math.max(1, ...rows.map((r) => r.length));
  const width = padX * 2 + cols * boxW + (cols - 1) * gapX;
  const height = padY * 2 + maxD * rowH + boxH;

  const pos = new Map<string, { x: number; y: number }>();
  rows.forEach((r, ri) => {
    const rowWidth = r.length * boxW + (r.length - 1) * gapX;
    const startX = Math.max(padX, (width - rowWidth) / 2);
    r.forEach((k, ci) => pos.set(k, { x: startX + ci * (boxW + gapX), y: padY + ri * rowH }));
  });

  const fmtPct = (raw: number) => {
    const pct = raw <= 1 ? raw * 100 : raw; // contract is 0..1; guard if a whole percent slips through
    return `${pct % 1 === 0 ? pct.toFixed(0) : pct.toFixed(1)}%`;
  };

  return (
    <>
    {/* The threshold the stored flags were classified at (the last resolve's), then the one in force now —
        as the API states them; the browser never re-classifies a flag. */}
    <div className="small mb-4" data-ubo-classified={classification?.basis ?? "not-stated"}>
      {uboClassificationText(classification)}
      {classification?.changed === true && <> <StatusChip status="THRESHOLD_CHANGED" label="THRESHOLD CHANGED SINCE RESOLVE" tone="warn"
        title={classification.note ?? "The threshold in force now differs from the one these flags were classified at; re-resolve to classify them at it"} /></>}
    </div>
    <div className="small muted mb-8" data-ubo-threshold={threshold?.source ?? "not-stated"}>{uboThresholdText(threshold)}</div>
    <div className="scroll-x" role="img" aria-label="Ownership graph: deterministic effective-ownership roll-up">
      <div className="ubo-graph" style={{ position: "relative", width, height, minWidth: width }}>
        <svg width={width} height={height} className="ubo-graph-svg" aria-hidden="true">
          <defs>
            <marker id="ubo-arrow" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto" markerUnits="userSpaceOnUse">
              <path d="M0,0 L8,3.5 L0,7 Z" />
            </marker>
          </defs>
          {edges.map((e, i) => {
            const p = pos.get(e.parentKey), ch = pos.get(e.childKey);
            if (!p || !ch) return null;
            const x1 = p.x + boxW / 2, y1 = p.y + boxH;
            const x2 = ch.x + boxW / 2, y2 = ch.y;
            const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
            const label = fmtPct(typeof e.ownershipPct === "number" ? e.ownershipPct : 0);
            return (
              <g key={i} className="ubo-edge">
                <line x1={x1} y1={y1} x2={x2} y2={y2} markerEnd="url(#ubo-arrow)" />
                <rect x={mx - 18} y={my - 9} width={36} height={17} rx={4} className="ubo-edge-labelbg" />
                <text x={mx} y={my + 3} textAnchor="middle" className="ubo-edge-label">{label}</text>
              </g>
            );
          })}
        </svg>
        {nodes.map((n) => {
          const p = pos.get(n.nodeKey);
          if (!p) return null;
          const eff = typeof n.effectiveOwnership === "number" ? n.effectiveOwnership : 0;
          const cls = [
            "ubo-gnode",
            `t-${String(n.nodeType || "ENTITY").toLowerCase()}`,
            n.needsReview ? "review" : n.ubo ? "ubo" : "",
          ].filter(Boolean).join(" ");
          return (
            <div key={n.nodeKey} className={cls} style={{ position: "absolute", left: p.x, top: p.y, width: boxW }}>
              <div className="ubo-gnode-type">{n.nodeType}</div>
              <div className="ubo-gnode-name" title={n.name}>{n.name || n.nodeKey}</div>
              {n.nodeType === "PERSON" && <div className="ubo-gnode-eff">{(eff * 100).toFixed(1)}% effective</div>}
              {(n.ubo || n.needsReview) && (
                <div className="ubo-gnode-badges">
                  {n.ubo && <span className="ubo-tag ubo">UBO</span>}
                  {n.needsReview && <span className="ubo-tag review">REVIEW</span>}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
    </>
  );
}

// Full onboarding form — a CENTERED modal. Risk-flag checkboxes are rendered from the
// config-driven RISK_FLAG catalogue, each with an inline "what it does" hint. Every regime-specific
// choice (jurisdiction, segment, sector, country, legal form) is a config-fed picker: nothing is
// pre-chosen by the screen — an admin-authored CODE_VALUE default may pre-fill a code field.

/** The onboarding form's own labels, for the policy's "still required" list (FIELD_POLICY COUNTERPARTY_ONBOARDING). */
const ONBOARDING_LABELS: Record<string, string> = {
  legalName: "Legal name", registrationNo: "Registration / trade-licence no", cin: "CIN", gstin: "GSTIN",
  legalForm: "Legal form", jurisdiction: "Jurisdiction", segment: "Segment", sector: "Sector", country: "Country",
  rmId: "Relationship Manager (RM)", groupTag: "Borrower group", homeBranchCode: "Home branch",
};

function CreateForm({ onClose, onDone }: {
  onClose: () => void;
  onDone: (cp: any) => void;
}) {
  const { actor, notify } = useApp();
  const { run, busy } = useAction();
  const catalogue = useAsync<any[]>(() => counterparty.riskFlags(), []);
  // The master engine serves records alphabetically by recordKey; re-sort by the catalogue's
  // own `order` so the checkboxes render in the intended sequence (matches ScreeningService).
  const flagDefs = [...(catalogue.data && catalogue.data.length ? catalogue.data : FALLBACK_FLAGS)]
    .sort((a: any, b: any) => (a?.payload?.order ?? 999) - (b?.payload?.order ?? 999));
  // RM directory — the ACTOR_ROLE master (users granted an RM role). No names are invented when it
  // cannot be read: the RM then defaults server-side to you, the creator.
  const rmDir = useRmDirectory();
  const jur = useOnboardingJurisdictions();
  const groupsQ = useAsync<any[]>(() => initiation.listGroups(), []);
  // The create path tags a group BY NAME (the server resolves groupTag case-insensitively), so a
  // name two groups share cannot be targeted from here — those are left out and tagged on Borrower
  // Groups instead, where the tag names the group's id.
  const groupNameCount = new Map<string, number>();
  for (const g of groupsQ.data ?? []) {
    const k = String(g?.name ?? "").trim().toLowerCase();
    if (k) groupNameCount.set(k, (groupNameCount.get(k) ?? 0) + 1);
  }
  const taggableGroups = (groupsQ.data ?? []).filter((g: any) => groupNameCount.get(String(g?.name ?? "").trim().toLowerCase()) === 1);
  const ambiguousGroups = (groupsQ.data ?? []).length - taggableGroups.length;
  const [f, setF] = useState<any>({
    legalName: "", legalForm: "", registrationNo: "", cin: "", gstin: "",
    jurisdiction: "", segment: "", sector: "", country: "",
    rmId: "", groupTag: "", homeBranchCode: "",
  });
  const [flags, setFlags] = useState<Record<string, boolean>>({});
  const [extracting, setExtracting] = useState(false);
  const [detected, setDetected] = useState<any | null>(null);
  const toggle = (k: string) => setFlags((prev) => ({ ...prev, [k]: !prev[k] }));
  const rmRequired = rmDir.rms.length > 0;
  // The form's FIELD_POLICY (Master Data → Field rules, form COUNTERPARTY_ONBOARDING): labels, help, show / hide
  // and required per field — the server enforces the same rules on onboarding.
  const pol = useFormPolicy("COUNTERPARTY_ONBOARDING", f);
  const missing = [
    !f.legalName.trim() && "legal name", !f.jurisdiction && "jurisdiction", !f.segment && "segment",
    rmRequired && !f.rmId && "RM",
    ...policyMissing(pol, f, ONBOARDING_LABELS),
  ].filter(Boolean) as string[];

  // PARSER EXTRACTS -> HUMAN CONFIRMS: upload one OR MORE trade licences / MOA / AOA; each is parsed
  // (Promise.allSettled, so one bad file never fails the batch) and the suggestions are MERGED
  // first-non-empty-wins across files. Nothing is committed - the human edits and submits. We only
  // fill an identity field the merged parse actually returned, never over a value already typed.
  const handleExtractMulti = async (files: File[]) => {
    if (!files.length) return;
    setExtracting(true);
    try {
      const results = await Promise.allSettled(files.map((file) => counterparty.extractDoc(file, undefined, actor)));
      const ok = results
        .filter((r): r is PromiseFulfilledResult<any> => r.status === "fulfilled")
        .map((r) => r.value);
      const failed = results.length - ok.length;
      const s = mergeSuggestions(ok);
      setF((prev: any) => ({
        ...prev,
        legalName: prev.legalName || extractText(s, "legalName"),
        registrationNo: prev.registrationNo || extractText(s, "registrationNo"),
        cin: prev.cin || extractText(s, "cin"),
        gstin: prev.gstin || extractText(s, "gstin"),
      }));
      setDetected(s);
      const n = ok.length;
      notify(
        s.contentDerived
          ? `Fields pre-filled from ${n} document${n === 1 ? "" : "s"} - review & edit before onboarding${failed ? ` (${failed} could not be read)` : ""}`
          : `No fields recognised - enter the details manually${failed ? ` (${failed} could not be read)` : ""}`,
        s.contentDerived ? "ok" : "err",
      );
    } catch (e: any) { notify(e.message, "err"); } finally { setExtracting(false); }
  };

  const submit = () => {
    if (missing.length) return;
    const body: any = {
      ...f, legalName: f.legalName.trim(),
      legalForm: f.legalForm || undefined, sector: f.sector || undefined, country: f.country || undefined,
      rmId: f.rmId || undefined, groupTag: f.groupTag || undefined,
      homeBranchCode: f.homeBranchCode || undefined,
      listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false,
      highRiskJurisdiction: false, complexOwnership: false, extraRiskFlags: {},
    };
    for (const [key, on] of Object.entries(flags)) {
      if (!on) continue;
      const field = KNOWN_FLAG_FIELD[key];
      if (field) body[field] = true; else body.extraRiskFlags[key] = true;
    }
    run(() => counterparty.create(body, actor), {
      success: (cp: any) => `Onboarded ${cp.legalName} · CDD ${cp.cddTier}`,
      onDone: (cp: any) => onDone(cp),
    });
  };

  return (
    <Modal
      title="New counterparty" wide onClose={onClose}
      sub="Onboard an obligor — segment, jurisdiction, sector/country and the risk flags that drive CDD intensity + screening."
      footer={<>
        {missing.length > 0 && <span className="small muted">Required: {missing.join(", ")}</span>}
        <Button kind="subtle" onClick={onClose}>Cancel</Button>
        <Button onClick={submit} busy={busy} disabled={missing.length > 0}>Onboard</Button>
      </>}
    >
      {/* PARSER EXTRACTS → HUMAN CONFIRMS: optional doc upload that pre-fills the identity fields.
          Advisory only — nothing is committed until the human reviews and clicks Onboard.
          ATTRIBUTION: the backend is counterparty-service's DocFieldExtractionService, which has no
          LlmClient and stamps audit.engine — text comes out of PDFBox (or a UTF-8 decode) and every
          field is a deterministic label/regex match. The lane is the deterministic one. */}
      <Panel title="Autofill from a document"
        right={<MultiFileInput
          accept=".pdf,.txt,.csv,.md,application/pdf,text/plain"
          disabled={extracting}
          buttonLabel={extracting ? "Extracting..." : "Choose documents"}
          ariaLabel="Autofill documents"
          onChange={(files) => { if (files.length) handleExtractMulti(files); }}
        />}>
        <GovFlow lane="det" ai="PARSER EXTRACTS" human="HUMAN CONFIRMS" note="trade licence · MOA · AOA — advisory, editable, never auto-committed" />
        <div className="sub mt-4">
          Upload one or more trade licences / MOA / AOA (PDF or text). The deterministic parser
          suggests the legal name, CIN, registration no and GSTIN from each document's own text,
          merged first-non-empty-wins - you still review, edit and submit.
        </div>
        {detected && (() => {
          // Everything below is advisory + NOT stored by the create form — the identity fields
          // above are the only ones this form persists. The richer profile fields (address,
          // directors, PAN/LEI/TAN, contact, …) belong to the borrower profile, where a
          // dedicated autofill (in the profile tabs) can pre-fill them into the editable state.
          const dirs = extractDirectors(detected);
          const chips: { k: string; label: string; v: string }[] = [];
          const push = (k: string, label: string) => {
            const v = extractField(detected, k);
            if (v != null && v !== "") chips.push({ k, label, v: suggestionText(v, k) });
          };
          push("pan", "PAN"); push("lei", "LEI"); push("tan", "TAN");
          push("incorporationDate", "incorporated");
          push("registeredAddress", "address");
          push("ownershipType", "ownership"); push("listingStatus", "listing");
          push("website", "website"); push("email", "email"); push("phone", "phone");
          push("natureOfBusiness", "business");
          const auditor = extractField(detected, "statutoryAuditorName") ?? extractField(detected, "statutoryAuditor");
          if (auditor) chips.push({ k: "auditor", label: "auditor", v: suggestionText(auditor, "auditor") });
          if (dirs.length) chips.push({ k: "directors", label: "directors", v: dirs.map((d) => d.name).join(", ") });
          if (chips.length === 0) return null;
          return (
            <div className="prov-chips mt-8">
              {/* Same deterministic parser as above (DocFieldExtractionService, no LlmClient,
                  audit.engine) - fields it recognised but has no onboarding input for. */}
              <DeterministicBadge label="ALSO DETECTED · advisory (not stored)" />
              {chips.map((c) => (
                <span key={c.k} className="prov-chip" title={c.v}>{c.label} · {c.v.length > 40 ? c.v.slice(0, 40) + "…" : c.v}</span>
              ))}
              <span className="sub w-100 mt-4">
                Profile fields are pre-fillable from the borrower profile's own autofill after onboarding — human confirms, nothing auto-committed.
              </span>
            </div>
          );
        })()}
      </Panel>
      <div className="mt-12">
        <PolicyField policy={pol} name="legalName" label="Legal name" required>
          <input value={f.legalName} onChange={(e) => setF({ ...f, legalName: e.target.value })} placeholder="e.g. Meridian Steel Ltd" />
        </PolicyField>
      </div>
      <div className="form-grid">
        <PolicyField policy={pol} name="registrationNo" label="Registration / trade-licence no" hint="CIN or trade-licence number">
          <input value={f.registrationNo} onChange={(e) => setF({ ...f, registrationNo: e.target.value })} placeholder="e.g. U27100MH2015PLC123456" />
        </PolicyField>
        <PolicyField policy={pol} name="cin" label="CIN" hint="India Corporate Identification Number">
          <input value={f.cin} onChange={(e) => setF({ ...f, cin: e.target.value })} placeholder="21-char CIN" />
        </PolicyField>
        <PolicyField policy={pol} name="gstin" label="GSTIN" hint="India GST identification number">
          <input value={f.gstin} onChange={(e) => setF({ ...f, gstin: e.target.value })} placeholder="15-char GSTIN" />
        </PolicyField>
        <PolicyField policy={pol} name="legalForm" label="Legal form" hint="Constitution — drives KYB documentation">
          <CodeSelect domain="LEGAL_FORM" value={f.legalForm} onChange={(v) => setF({ ...f, legalForm: v })} placeholder="— choose —" />
        </PolicyField>
        <PolicyField policy={pol} name="jurisdiction" label="Jurisdiction" required
          hint="Only the jurisdictions open for onboarding are listed (Master Data → Jurisdiction availability)."
          error={jur.error ? `Jurisdictions unavailable — ${jur.error}` : null}>
          <Select value={f.jurisdiction} onChange={(v) => setF({ ...f, jurisdiction: v })}
            options={jur.options} placeholder={jur.loading ? "Loading…" : "— choose —"} ariaLabel="Jurisdiction" />
        </PolicyField>
        <PolicyField policy={pol} name="segment" label="Segment" required>
          <CodeSelect domain="SEGMENT" value={f.segment} onChange={(v) => setF({ ...f, segment: v })} placeholder="— choose —" />
        </PolicyField>
        <PolicyField policy={pol} name="sector" label="Sector">
          <CodeSelect domain="SECTOR" value={f.sector} onChange={(v) => setF({ ...f, sector: v })} placeholder="— choose —" />
        </PolicyField>
        <PolicyField policy={pol} name="country" label="Country">
          <CodeSelect domain="COUNTRY" value={f.country} onChange={(v) => setF({ ...f, country: v })} placeholder="— choose —" />
        </PolicyField>
        <PolicyField policy={pol} name="rmId" label="Relationship Manager (RM)" required={rmRequired}
          hint="Owning RM — drives coverage & segregation-of-duties. From the ACTOR_ROLE directory.">
          <Select value={f.rmId} onChange={(v) => setF({ ...f, rmId: v })} placeholder="— select RM —"
            options={rmDir.rms} autoSingle={false} ariaLabel="Relationship Manager" />
        </PolicyField>
        <PolicyField policy={pol} name="groupTag" label="Borrower group (optional)" hint="Tags the obligor to an existing group for combined exposure">
          <Select value={f.groupTag} onChange={(v) => setF({ ...f, groupTag: v })} placeholder="— ungrouped —" autoSingle={false}
            options={taggableGroups.map((g: any) => ({ code: String(g.name), label: `${g.name} · ${g.reference}` }))}
            ariaLabel="Borrower group" />
        </PolicyField>
        <PolicyField policy={pol} name="homeBranchCode" label="Home branch"
          hint="Optional: the branch that holds the relationship. Recorded on the counterparty; nothing routes on it yet.">
          <BranchPicker value={f.homeBranchCode} onChange={(v) => setF({ ...f, homeBranchCode: v })} ariaLabel={term("Home branch")} />
        </PolicyField>
      </div>
      {rmDir.error && <DegradedNotice source="RM directory" error={rmDir.error}>no RM can be picked — the RM defaults server-side to you, the creator</DegradedNotice>}
      <div className="small muted">
        A new group is created on <NavLink to="groups">Borrower Groups</NavLink>, then picked here.
        {ambiguousGroups > 0 && <> {ambiguousGroups} group(s) share a name with another group and are tagged on Borrower Groups instead.</>}
      </div>
      <div className="sub mt-8">
        Risk flags <InfoDot text="Each flag's advisory screening (severity/score/list) is configurable in the RISK_FLAG master; CDD-tier triggers are authored in the jurisdiction's CDD_TIERS pack. Flags never move an authoritative rating, pricing or CDD figure of record." />
      </div>
      <div className="form-grid">
        {flagDefs.map((r: any) => (
          <div key={r.recordKey} className="ask-check" title={flagImpact(r.payload)}>
            <label>
              <input type="checkbox" checked={!!flags[r.recordKey]} onChange={() => toggle(r.recordKey)} />
              <span>
                {r.payload?.label || humanize(r.recordKey)}
                {r.payload?.cddImpact === "ENHANCED" && <> <StatusChip status="ENHANCED" tone="warn" /></>}
                {r.payload?.cddImpact === "SIMPLIFIED" && <> <StatusChip status="SIMPLIFIED" tone="info" /></>}
              </span>
            </label>
          </div>
        ))}
      </div>
    </Modal>
  );
}

// CRM as system-of-record: pull a borrower and create it as a GOVERNED PROSPECT (centered modal).
function PullBorrowerForm({ onClose, onDone }: {
  onClose: () => void;
  onDone: (r: any) => void;
}) {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const [crmId, setCrmId] = useState("");
  const [result, setResult] = useState<any>(null);
  const submit = () => run(() => initiation.pullBorrower(crmId.trim() ? { crmId: crmId.trim() } : {}, actor), {
    success: (r: any) => r.created ? `Governed prospect created: ${r.counterpartyRef}`
      : r.matchedExisting ? "Idempotent re-pull — counterparty already created from this CRM id"
      : `Linked to existing counterparty (${r.dedupMatches} dedup match${r.dedupMatches === 1 ? "" : "es"})`,
    onDone: (r: any) => { setResult(r); onDone(r); },
  });
  return (
    <Modal
      title="Pull borrower from CRM" onClose={onClose}
      sub="CRM is the system-of-record for obligor creation. A pull always yields a governed PROSPECT — a named human then promotes it to an obligor."
      footer={<><Button kind="subtle" onClick={onClose}>Close</Button>
        <Button onClick={submit} busy={busy}>Pull from CRM</Button></>}
    >
      <GovFlow lane="source" ai="CRM PULL" human="HUMAN PROMOTES → OBLIGOR"
        note="dedup · negative-check · idempotency · audit all fire" />
      <div className="spacer" />
      <Field label="CRM borrower id" hint="Leave blank to pull the feed's default sample borrower.">
        <input value={crmId} onChange={(e) => setCrmId(e.target.value)} placeholder="e.g. CRM-1001" />
      </Field>
      <div className="mt-4 small">
        <SimChip title="The CRM source is simulated by default (no external system). Set helix.crm.fetch.base-url at deployment for a live pull." />{" "}
        CRM fetch is a dummy integration until a live CRM base-url is configured.
      </div>
      {result && (
        <div className="mt-12">
          <div className="btnrow">
            <StatusChip status="PROSPECT" tone="warn" />
            <StatusChip status={result.lifecycleStatus} />
            {result.created && <StatusChip status="CREATED" tone="ok" />}
            {result.matchedExisting && <StatusChip status="IDEMPOTENT RE-PULL" tone="info" />}
            {!result.created && !result.matchedExisting && result.dedupMatches > 0 && <StatusChip status="DEDUP-LINKED" tone="info" />}
            {result.negativeHit && <StatusChip status="NEGATIVE-LIST HIT" tone="bad" />}
          </div>
          <div className="mt-8">
            <KeyValue items={[
              ["Reference", <span className="ref">{result.counterpartyRef}</span>],
              ["CRM id", result.crmId || "—"],
              ["Record type", result.recordType],
              ["Dedup matches", result.dedupMatches],
            ]} />
          </div>
          {result.message && <div className="mt-8"><Notice kind="gate">{result.message}</Notice></div>}
        </div>
      )}
    </Modal>
  );
}

// Provenance chip row: figure → source → version trace on every ingested record.
function ProvChips({ rec }: { rec: any }) {
  return (
    <div className="prov-chips">
      <span className="prov-chip">source · {rec.sourceSystem}</span>
      {rec.sourceVendor && <span className="prov-chip">vendor · {rec.sourceVendor}</span>}
      {rec.payloadVersion && <span className="prov-chip">v · {rec.payloadVersion}</span>}
      {rec.sourceReference && <span className="prov-chip">ref · {rec.sourceReference}</span>}
      <span className="prov-chip">retrieved · {fmt.dateTime(rec.retrievedAt)}</span>
    </div>
  );
}

// Auto data fetch — advisory INPUTS pulled from (simulated) source systems (credit bureau + CRM).
// The feed records state no currency for their amounts, so amounts are quoted as plain figures.
function AutoFetch({ id }: { id: number }) {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const bureau = useAsync<any>(() => sourceIngest.latestBureau(id), [id]);
  const crm = useAsync<any>(() => sourceIngest.latestCrm(id), [id]);
  const pullBureau = () => run(() => sourceIngest.pullBureau(id, actor), {
    success: (r: any) => r?.duplicate ? "Idempotent replay — bureau report already ingested" : "Bureau report pulled (advisory input)",
    reload: bureau.reload,
  });
  const pullCrm = () => run(() => sourceIngest.pullCrm(id, actor), {
    success: (r: any) => r?.duplicate ? "Idempotent replay — CRM profile already ingested" : "CRM profile pulled (advisory input)",
    reload: crm.reload,
  });
  const plain = (v: any) => (v == null ? "—" : <span className="num">{fmt.moneyFull(v, "")} <span className="small muted">(currency not stated by the feed)</span></span>);
  return (
    <Card title="Auto data fetch" sub="Pull credit-bureau + CRM data from source systems."
      right={<SourceBadge source="BUREAU · CRM" simulated />}>
      <div className="prov-chips">
        <Unchanged label="OF RECORD · UNCHANGED" />
        <span className="small muted">A pulled record is an advisory input with provenance — it never moves the authoritative rating, pricing or CDD figure of record.</span>
      </div>
      <div className="grid cols-2 mt-12">
        <Panel title={<>Credit bureau <SimChip /></>}
          right={<Button kind="subtle" size="sm" busy={busy} onClick={pullBureau}>Pull bureau report</Button>}>
          <div className="sub">Score · tradelines · delinquencies</div>
          <AsyncState q={bureau} what="the bureau report" notFoundIsEmpty
            empty={{ glyph: "↧", title: "No bureau report yet", sub: "Pull a report to populate this panel." }}>
            {(b: any) => (
              <>
                <ProvChips rec={b} />
                <div className="mt-8">
                  <KeyValue items={[
                    ["Bureau score", <>{b.creditScore ?? "—"} {b.scoreModel && <span className="small muted">{b.scoreModel}</span>}</>],
                    ["Inquiries (6m)", b.inquiriesLast6m ?? "—"],
                    ["Delinquencies (24m)", b.delinquenciesLast24m ?? "—"],
                    ["Open tradelines", b.openTradelines ?? "—"],
                    ["Total outstanding", plain(b.totalOutstanding)],
                    ...(b.oldestAccountMonths != null ? [["Oldest account", `${b.oldestAccountMonths} mo`] as [ReactNode, ReactNode]] : []),
                  ]} />
                </div>
              </>
            )}
          </AsyncState>
        </Panel>
        <Panel title={<>CRM profile <SimChip /></>}
          right={<Button kind="subtle" size="sm" busy={busy} onClick={pullCrm}>Pull CRM profile</Button>}>
          <div className="sub">Relationship · products · segment</div>
          <AsyncState q={crm} what="the CRM profile" notFoundIsEmpty
            empty={{ glyph: "↧", title: "No CRM profile yet", sub: "Pull a profile to populate this panel." }}>
            {(p: any) => (
              <>
                <ProvChips rec={p} />
                <div className="mt-8">
                  <KeyValue items={[
                    ["CRM id", p.crmId || "—"],
                    ["Account", p.accountName || "—"],
                    ["Relationship mgr", p.relationshipManager || "—"],
                    ["Segment", p.segment || "—"],
                    ["Relationship value", plain(p.relationshipValue)],
                    ["Lifecycle stage", p.lifecycleStage || "—"],
                    ...((p.productsHeld || []).length > 0 ? [["Products", p.productsHeld.join(", ")] as [ReactNode, ReactNode]] : []),
                  ]} />
                </div>
              </>
            )}
          </AsyncState>
        </Panel>
      </div>
    </Card>
  );
}

/**
 * Theme I: the maker of a counterparty a channel's intake created, as the server's two gates take it. Its creator is
 * the channel's API client, which no person can equal, so the maker is the person who ADOPTED it on Channel Intake,
 * and before that adoption the gate is refused. The conditions are the server's own:
 * InitiationService.approveObligor (any stated sourceChannel) and CounterpartyService.verifyKyc (a sourceChannel and
 * an apiclient.* creator). null = an ordinary counterparty, whose gates are unchanged.
 */
function channelMaker(c: any, gate: "promote" | "signoff"): { channel: string; adopter: string | null } | null {
  const channel = c?.sourceChannel;
  if (gate === "promote" ? !String(channel ?? "").trim()
    : channel == null || !String(c?.createdBy ?? "").toLowerCase().startsWith("apiclient.")) return null;
  const adopter = String(c?.intakeAdoptedBy ?? "").trim();
  return { channel: String(channel), adopter: adopter || null };
}

/** The reason a channel counterparty's gate is refused before its adoption (the server's 403, said before the click). */
const notAdoptedReason = (channel: string, act: string) =>
  `This counterparty came in through the ${humanize(channel)} channel and no one has adopted it as its maker yet: `
  + `adopt it first on Channel Intake, then a different person ${act}`;

// Prospect-stage actions — the promotion step. A prospect is promoted to an obligor
// (initiation.approve) by a named human who differs from the creator (SoD, enforced server-side).
function ProspectActions({ id, c, onDone }: { id: number; c: any; onDone: () => void }) {
  const { actor } = useApp();
  const { run, busy, refusal } = useAction();
  // The blocker list is an optional enrichment: its failure renders a DegradedNotice, never a blank.
  const summary = useAsync<any>(() => initiation.summary(id), [id]);
  const s = summary.data;
  const blockers: string[] = (s?.blockers || []) as string[];
  const creator = c.createdBy || c.rmId;
  // A channel prospect's maker is its adopter (Theme I), and it is refused until someone adopts it.
  const viaChannel = channelMaker(c, "promote");
  const rule = viaChannel ? "ADOPTER ≠ PROMOTER" : "CREATOR ≠ PROMOTER";
  const sod = viaChannel
    ? (viaChannel.adopter ? sodReason(actor, { maker: viaChannel.adopter, rule, makerRole: "adopter (maker)" })
      : notAdoptedReason(viaChannel.channel, "promotes it"))
    : sodReason(actor, { maker: creator, rule, makerRole: "creator" });
  const promote = () => run(() => initiation.approve(id, actor), {
    confirm: {
      title: `Promote ${c.legalName} to an obligor?`,
      body: "A named-human decision: the prospect becomes an obligor and can carry deals.",
      confirmLabel: "Promote",
    },
    success: "Prospect promoted to obligor",
    onDone,
  });
  const drop = () => run((input) => initiation.decide(id, { proceed: false, reason: String(input?.reason ?? "") }, actor), {
    confirm: {
      title: `Drop the prospect ${c.legalName}?`, tone: "danger", confirmLabel: "Drop prospect",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
    success: "Prospect dropped",
    onDone,
  });
  return (
    <div className="mt-8">
      {viaChannel ? (
        <Notice kind="gate" lane="human" laneLabel="NAMED HUMAN DECIDES">
          This is a governed PROSPECT (a draft lead) that came in through the {humanize(viaChannel.channel)} channel,
          not yet an obligor. A named human now <strong>promotes it to an obligor</strong>. The promoter must differ
          from the person who adopted it as its maker ({viaChannel.adopter || "not adopted yet"}) — segregation of duties.
        </Notice>
      ) : (
        <Notice kind="gate" lane="human" laneLabel="NAMED HUMAN DECIDES">
          This is a governed PROSPECT (a draft lead), not yet an obligor. A named human now{" "}
          <strong>promotes it to an obligor</strong>. The promoter must differ from the creator
          ({creator || "—"}) — segregation of duties.
        </Notice>
      )}
      {summary.error && <DegradedNotice source="Prospect summary" error={summary.error}>the blocker list is not shown</DegradedNotice>}
      {blockers.length > 0 && (
        <div className="mt-8">
          <Notice kind="warn" title="Blockers">
            <ul className="mb-0">{blockers.map((b, i) => <li key={i}>{b}</li>)}</ul>
          </Notice>
        </div>
      )}
      <div className="btnrow mt-12">
        <GateButton allowed={!sod} reason={sod} busy={busy} onClick={promote}>Promote to obligor</GateButton>
        <Button kind="ghost" busy={busy} onClick={drop}>Drop prospect…</Button>
      </div>
      {refusal && <div className="mt-8"><RefusalNotice message={refusal} rule={rule} /></div>}
    </div>
  );
}

// A single screening-hit rationale cell — provenance per the hit's own rationaleSource (contract
// §3.2, critic 22): AI → ProvenanceBadge(true); EXTERNAL → the screening vendor (source lane);
// HUMAN → a named human's rationale; NONE → awaiting one, which a named human may enter.
function RationaleCell({ hit, onSaved }: { hit: any; onSaved: () => void }) {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const src = String(hit.rationaleSource ?? "").toUpperCase();
  const body: string = (src === "HUMAN" ? hit.humanRationale : hit.aiRationale) || "";
  const snippet = body.length > 48 ? body.slice(0, 48) + "…" : body;
  const addRationale = () => run((input) => counterparty.setRationale(hit.id, String(input?.rationale ?? ""), actor), {
    confirm: {
      title: "Record a rationale for this hit",
      body: "No model drafted a rationale. Yours is recorded as a named-human rationale under your name.",
      confirmLabel: "Record rationale",
      fields: [{ name: "rationale", label: "Rationale", kind: "textarea", required: true }],
    },
    success: "Rationale recorded",
    reload: onSaved,
  });
  // ui-contract: allow ai-badge-needs-reason — branch keyed on the server's own rationaleSource === "AI" (critic correction 23 mapping)
  if (src === "AI") return <span title={body}><ProvenanceBadge modelDrafted aiLabel="AI RATIONALE · advisory" /> <span className="small muted">{snippet}</span></span>;
  if (src === "EXTERNAL") return <span title={body}><SourceBadge source="SCREENING VENDOR" /> <span className="small muted">{snippet}</span></span>;
  if (src === "HUMAN") return <span title={body}><HumanBadge label="HUMAN RATIONALE" /> <span className="small muted">{snippet}</span></span>;
  if (!src && body) return <span title={body}><ProvenanceBadge /> <span className="small muted">{snippet}</span></span>;
  return (
    <span className="row gap-6">
      <StatusChip status="AWAITING" label="AWAITING RATIONALE" />
      <Button kind="subtle" size="sm" busy={busy} onClick={addRationale}>Add rationale…</Button>
    </span>
  );
}

// "Suggested from documents" — PENDING borrower-profile prefill suggestions routed from confirmed
// doc-intel extractions (KYC / constitution / UBO / bank / bureau / tax). A named human Accepts
// (the audited human gate + profile write) or Dismisses each. No authoritative figure is touched.
// ATTRIBUTION: produced by counterparty-service's ProfileSuggestionService, which injects NO
// LlmClient and stamps audit.engine — it cannot call a model under ANY configuration; the fields
// arrive already extracted and are only re-keyed onto borrower-profile field names.
/** The borrower profile's own label for a profile field key (PROFILE_POLICY_FIELDS), else its humanised key. */
const PROFILE_FIELD_LABELS: Record<string, string> = Object.fromEntries(
  Object.values(PROFILE_POLICY_FIELDS).flat().map((f) => [f.key, f.label.replace(/\s*\(table\)\s*$/i, "")]),
);
/** Statutory identifiers humanizeKey does not know as acronyms ("cin" would read "Cin"). */
const ID_LABELS: Record<string, string> = { cin: "CIN", gstin: "GSTIN", lei: "LEI", llpin: "LLPIN", uen: "UEN", trn: "TRN", vat: "VAT" };
const profileFieldLabel = (k: string) => PROFILE_FIELD_LABELS[k] ?? ID_LABELS[k.toLowerCase()] ?? humanizeKey(k);
/** A value that needs a block (an object, or a list holding objects) rather than an inline chip. */
const isStructuredValue = (v: unknown) =>
  v != null && typeof v === "object" && (!Array.isArray(v) || v.some((x) => x != null && typeof x === "object"));
/** A chip's text: a scalar through formatScalar, a list of scalars joined ", " (plainText) — never JSON. */
const suggestionText = (v: unknown, k: string) => (Array.isArray(v) ? plainText(v) || "—" : formatScalar(v, k));

function ProfileSuggestions({ reference, onAccept }: { reference: string; onAccept: (s: any) => Promise<void> }) {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const sugg = useAsync<any[]>(() => profileSuggestions.list(reference), [reference]);
  const cellValue = (cell: any) =>
    cell && typeof cell === "object" && !Array.isArray(cell) && "value" in cell ? cell.value : cell;
  const cellConf = (cell: any) =>
    cell && typeof cell === "object" && !Array.isArray(cell) && cell.confidence != null ? Number(cell.confidence) : null;
  const accept = (s: any) => run(() => onAccept(s), { success: "Suggestion accepted - profile updated", reload: sugg.reload });
  const dismiss = (s: any) => run(() => profileSuggestions.dismiss(s.id, actor), {
    confirm: {
      title: "Dismiss this suggestion?", tone: "danger", confirmLabel: "Dismiss",
      body: "Nothing is written to the borrower profile. (The server records no reason for a dismissal.)",
    },
    success: "Suggestion dismissed",
    reload: sugg.reload,
  });
  return (
    <Card title="Suggested from documents"
      sub="Advisory borrower-profile prefills from confirmed document extractions - a named human accepts each."
      right={<DeterministicBadge label="DETERMINISTIC · ADVISORY" />}>
      <GovFlow lane="det" ai="PARSER SUGGESTS" human="HUMAN ACCEPTS"
        note="KYC / constitution / UBO / bank / bureau / tax docs - deterministic re-key, advisory, human-gated" />
      <div className="mt-12">
        <AsyncState q={sugg} what="profile suggestions" isEmpty={(d) => d.length === 0}
          empty={{
            glyph: "◇", title: "No pending suggestions",
            sub: "A confirmed extraction on Document Intelligence routes its borrower-profile fields here.",
            action: <NavLink to="docintel">Open Document Intelligence →</NavLink>,
          }}>
          {(items) => (
            <>
              {items.map((s: any) => {
                const cells = Object.entries(s.fields || {});
                return (
                  <Panel key={s.id}
                    title={<>Source: {humanizeKey(s.sourceType ?? "") || "Document"}{s.sourceRef ? ` - ${s.sourceRef}` : ""} <span className="small muted">{fmt.dateTime(s.createdAt)}</span></>}
                    right={<span className="btnrow">
                      <Button size="sm" busy={busy} onClick={() => accept(s)}>Accept</Button>
                      <Button kind="subtle" size="sm" busy={busy} onClick={() => dismiss(s)}>Dismiss…</Button>
                    </span>}>
                    {/* §8A: a scalar (or a list of names) reads as a labelled chip; a structured value — keyPersons
                        [{personType, name, designation, din, …}] — as a small table under its label. Every field
                        shown, the profile's own label first, the stored key in a title; never [object Object]. */}
                    <div className="prov-chips">
                      {cells.length === 0
                        ? <span className="muted">No fields.</span>
                        : cells.filter(([, cell]) => !isStructuredValue(cellValue(cell))).map(([k, cell]) => {
                            const v = suggestionText(cellValue(cell), k);
                            const conf = cellConf(cell);
                            return (
                              <span key={k} className="prov-chip" title={`${profileFieldLabel(k)} (${k}): ${v}`}>
                                {profileFieldLabel(k)}: {v.length > 40 ? v.slice(0, 40) + "…" : v}
                                {conf != null && <span className="small muted"> {Math.round(conf * 100)}%</span>}
                              </span>
                            );
                          })}
                    </div>
                    {cells.filter(([, cell]) => isStructuredValue(cellValue(cell))).map(([k, cell]) => {
                      const conf = cellConf(cell);
                      return (
                        <div key={k} className="stack mt-8" data-suggestion-field={k}>
                          <span className="small" title={k}>
                            <strong>{profileFieldLabel(k)}</strong>
                            {conf != null && <span className="muted"> · {Math.round(conf * 100)}% confidence</span>}
                          </span>
                          <ValueView value={cellValue(cell)} k={k} maxRows={8} />
                        </div>
                      );
                    })}
                  </Panel>
                );
              })}
            </>
          )}
        </AsyncState>
      </div>
    </Card>
  );
}

// Post-record document store for the selected counterparty. Upload MULTIPLE files at once, each
// stored via the DMS multipart endpoint (subjectType COUNTERPARTY + subjectRef), looped with
// Promise.allSettled so one bad file cannot fail the batch — per-file status is surfaced. The
// stored StoredDocument rows are listed below (name / type / size / date / uploader).
function DocumentsSection({ reference }: { reference: string }) {
  const { actor, notify } = useApp();
  const docsAsync = useAsync<any[]>(() => documents.listForSubject("COUNTERPARTY", reference), [reference]);
  // E1: each stored document's integrity report from counterparty-service's DMS (the same shared store).
  const checks = useIntegrity("counterparty", reference, "COUNTERPARTY");
  const [files, setFiles] = useState<File[]>([]);
  const [status, setStatus] = useState<Record<string, MultiFileStatus>>({});
  const [busy, setBusy] = useState(false);
  const rows = docsAsync.data || [];

  const upload = async () => {
    if (!files.length || busy) return;
    setBusy(true);
    setStatus(Object.fromEntries(files.map((f) => [f.name, "pending" as MultiFileStatus])));
    const results = await Promise.allSettled(
      files.map((f) => documents.storeForSubject("COUNTERPARTY", reference, f, actor)));
    const next: Record<string, MultiFileStatus> = {};
    let ok = 0, failed = 0;
    results.forEach((r, i) => {
      const name = files[i].name;
      if (r.status === "fulfilled") { next[name] = "done"; ok += 1; } else { next[name] = "error"; failed += 1; }
    });
    setStatus(next);
    setBusy(false);
    notify(`${ok} document${ok === 1 ? "" : "s"} stored${failed ? `, ${failed} failed` : ""}`, ok === 0 ? "err" : "ok");
    docsAsync.reload();
    checks.reload();
  };
  const cols: Col<any>[] = [
    { key: "filename", header: "Name" },
    { key: "contentType", header: "Type", render: (d) => <span className="small muted">{d.contentType || "—"}</span> },
    { key: "sizeBytes", header: "Size", align: "right", value: (d) => d.sizeBytes ?? 0, render: (d) => sizeLabel(d.sizeBytes) },
    { key: "createdAt", header: "Stored", nowrap: true, value: (d) => d.createdAt ?? "", render: (d) => fmt.dateTime(d.createdAt) },
    { key: "uploadedBy", header: "By", render: (d) => d.uploadedBy || "—" },
    { key: "integrity", header: "Integrity", sortable: false, csv: false,
      render: (d) => <IntegrityCell svc="counterparty" storedId={d.id} report={checks.data?.[Number(d.id)]}
        onChanged={() => { checks.reload(); docsAsync.reload(); }} /> },
  ];

  return (
    <Card title="Documents"
      sub="Store KYC / constitution / financial documents against this counterparty (real DMS multipart upload)."
      right={<Badge kind="info">{rows.length}</Badge>}>
      <MultiFileInput
        files={files}
        status={status}
        disabled={busy}
        buttonLabel="Choose files"
        ariaLabel="Counterparty documents"
        onChange={(fs) => { setFiles(fs); setStatus({}); }}
      />
      <div className="btnrow mt-8">
        <Button onClick={upload} busy={busy} disabled={files.length === 0}>
          Upload{files.length ? ` ${files.length}` : ""}
        </Button>
      </div>
      <div className="mt-12">
        <AsyncState q={docsAsync} what="stored documents" isEmpty={(d) => d.length === 0}
          empty={{ glyph: "▤", title: "No documents stored yet", sub: "Choose files above and upload them to the DMS." }}>
          {(d) => <DataTable id="cp-documents" columns={cols} rows={d} rowKey={(x) => String(x.id)} initialPageSize={10}
            initialSort={{ key: "createdAt", dir: "desc" }} />}
        </AsyncState>
      </div>
      {rows.length > 0 && <div className="mt-12"><GapReportCard svc="counterparty" subjectRef={reference} subjectType="COUNTERPARTY" /></div>}
    </Card>
  );
}

/** Focus `tab:<x>` values (contract §2.6) → the tab key. */
const TAB_FOCUS: Record<string, string> = {
  kyc: "kyc", cdd: "kyc", profile: "profile", borrower: "profile", suggestions: "suggestions",
  screening: "screening", ubo: "ubo", people: "people", "external-ratings": "external-ratings", lifecycle: "lifecycle",
  fetch: "fetch", documents: "documents", "external-data": "external-data",
};

function Detail({ id, onChange }: { id: number; onChange: () => void }) {
  const { actor, notify, roles, ref: activeRef } = useApp();
  const { run, busy, refusal } = useAction();
  const [tab, setTab] = useState<string>("kyc");
  const [unknownTab, setUnknownTab] = useState<string | null>(null);
  // `tab:<x>` or, from routeFor, `tab:<x>:<record id>` (e.g. tab:screening:12) — the tab is the first segment.
  const tabOf = (v?: string) => (v ? TAB_FOCUS[v.split(":")[0]] : undefined);
  const focusTab = useFocus("tab", (v) => {
    const t = tabOf(v);
    if (t) { setTab(t); setUnknownTab(null); } else setUnknownTab(v);
  });
  useEffect(() => { const t = tabOf(focusTab); if (t) setTab(t); }, [focusTab]);
  const cp = useAsync<any>(() => counterparty.get(id), [id]);
  const hits = useAsync<any[]>(() => counterparty.screening(id), [id]);
  // Combined UBO read model (nodes AND edges) so the deterministic ownership tree renders on load.
  // The graph also states the UBO threshold its flags are classified against (counterparty V109.x):
  // optional, so a service that predates it renders "threshold not stated".
  // It also carries the last resolve's narrative and that narrative's OWN provenance flag
  // (narrativeLlmDrafted, the UBO_RESOLVED event's modelCall) — the badge follows it, and a service
  // that states no boolean leaves it PROVENANCE NOT STATED.
  const graph = useAsync<{
    nodes: any[]; edges: any[];
    uboThreshold?: number | null; uboThresholdPct?: number | null; uboThresholdSource?: string | null; jurisdiction?: string | null;
    narrative?: string | null; narrativeLlmDrafted?: boolean | null; narrativeAt?: string | null;
    classifiedThreshold?: number | null; classifiedThresholdPct?: number | null; classifiedThresholdSource?: string | null;
    classifiedJurisdiction?: string | null; classifiedAt?: string | null; classificationBasis?: string | null;
    thresholdChangedSinceResolve?: boolean | null; classificationNote?: string | null;
  }>(() => counterparty.uboGraph(id), [id]);
  const uboNarrativeDrafted = typeof graph.data?.narrativeLlmDrafted === "boolean" ? graph.data.narrativeLlmDrafted : undefined;
  const owners = useAsync<any[]>(() => initiation.ownership(id), [id]);
  const ownPolicy = useOwnershipPolicy();
  const groupsQ = useAsync<any[]>(() => initiation.listGroups(), []);
  const rmDir = useRmDirectory();
  const { deals } = useDeals();
  const [uboError, setUboError] = useState<string | null>(null);
  const [ownerError, setOwnerError] = useState<string | null>(null);
  const profileAsync = useAsync<any>(() => counterparty.profile(id), [id]);
  const [uboNodes, setUboNodes] = useState<UboNode[]>(SAMPLE_UBO_NODES);
  const [uboEdges, setUboEdges] = useState<UboEdge[]>(SAMPLE_UBO_EDGES);
  // Guided "Add owner" input state (friendlier than the raw tables). Ownership entered as a whole
  // percent (0–100) and converted to the 0..1 fraction the API stores.
  const [owner, setOwner] = useState<{ name: string; type: "PERSON" | "ENTITY"; country: string; child: string; pct: string }>(
    { name: "", type: "PERSON", country: "", child: "", pct: "" });
  // Inner sub-nav within the "Borrower profile" top tab (the 7 config-governed sections).
  const [profileTab, setProfileTab] = useState("constitution");
  // Editable local copy of BorrowerProfileData, seeded from the loaded view and
  // re-seeded on every reload (so a save picks up server-side normalisation).
  const [pform, setPform] = useState<any>(null);
  const [extractingProfile, setExtractingProfile] = useState(false);
  const [profileDetected, setProfileDetected] = useState<any | null>(null);
  useEffect(() => { if (profileAsync.data) setPform(profileAsync.data.profile || {}); }, [profileAsync.data]);
  // Seed the editable ownership structure from the fetched deterministic graph ONCE per counterparty:
  // if it has nodes, map them into the editor shape; otherwise keep the SAMPLE placeholder so a
  // brand-new counterparty still has something to edit.
  //
  // Guarded on BOTH (a) a genuinely-new graph.data object reference — useAsync keeps the previous
  // data during a refetch, so this skips the stale object a counterparty switch briefly shows — and
  // (b) once-per-id. Without (b), an UNRELATED action (Run screening, Sign off, …) calls act() →
  // graph.reload(), which mints a fresh graph.data object and would otherwise re-seed the editor and
  // silently discard whatever the user just typed into "Add owner" / the raw tables. The visual tree
  // reads graph.data directly, so it still refreshes after a resolve regardless of this guard.
  const uboGraphRef = useRef<any>(null);
  const uboSeededId = useRef<any>(null);
  useEffect(() => {
    const g = graph.data;
    if (!g || g === uboGraphRef.current) return;   // ignore re-renders with the same (possibly stale) object
    uboGraphRef.current = g;
    if (uboSeededId.current === id) return;          // already seeded this counterparty — preserve edits
    uboSeededId.current = id;
    if (Array.isArray(g.nodes) && g.nodes.length) {
      setUboNodes(g.nodes.map((n: any) => ({
        key: n.nodeKey, name: n.name, type: n.nodeType, country: n.country || "", confidence: n.confidence ?? 1,
      })));
      setUboEdges((Array.isArray(g.edges) ? g.edges : []).map((e: any) => ({
        parent: e.parentKey, child: e.childKey, ownershipPct: e.ownershipPct,
      })));
    } else {
      setUboNodes(SAMPLE_UBO_NODES);
      setUboEdges(SAMPLE_UBO_EDGES);
    }
  }, [graph.data, id]);
  const completeness = profileAsync.data?.completeness;
  const peopleReadiness = useKycPeopleReadiness(id);

  // ---- resolved field-level policy (from the GET's `policy` block) ----
  // Build tab → field → {hidden, mandatory}. A field NOT listed defaults to visible + optional.
  // Defensive: absent/empty policy ⇒ everything renders exactly as before.
  const policyByTab: Record<string, Record<string, { hidden?: boolean; mandatory?: boolean }>> = {};
  for (const pt of (profileAsync.data?.policy?.tabs || [])) {
    const m: Record<string, { hidden?: boolean; mandatory?: boolean }> = {};
    for (const fld of (pt?.fields || [])) if (fld?.key) m[fld.key] = { hidden: !!fld.hidden, mandatory: !!fld.mandatory };
    policyByTab[pt.key] = m;
  }
  const fieldPol = (tabKey: string, fieldKey: string) => policyByTab[tabKey]?.[fieldKey] || {};
  const isHidden = (tabKey: string, fieldKey: string) => !!fieldPol(tabKey, fieldKey).hidden;
  const isMand = (tabKey: string, fieldKey: string) => !!fieldPol(tabKey, fieldKey).mandatory;
  // Policy-aware scalar field: hidden ⇒ not rendered; mandatory ⇒ the red `*` required affordance.
  const PF = (tabKey: string, key: string, label: string, control: ReactNode, hint?: string): ReactNode =>
    isHidden(tabKey, key) ? null
      : <Field key={key} label={label} hint={hint} required={isMand(tabKey, key)}>{control}</Field>;
  // Policy-aware boolean flag (hidden ⇒ not rendered; mandatory is not meaningful for a checkbox).
  const PBool = (tabKey: string, key: string, label: string): ReactNode =>
    isHidden(tabKey, key) ? null : boolField(key, label);
  // A small red `*` heading affordance for a mandatory child-record collection.
  const reqMark = (tabKey: string, key: string): ReactNode =>
    isMand(tabKey, key) ? <> <StatusChip tone="warn" label="MANDATORY" /></> : null;

  const reloadCore = () => { cp.reload(); hits.reload(); graph.reload(); owners.reload(); peopleReadiness.reload(); onChange(); };
  const act = (fn: (input?: Record<string, string | boolean>) => Promise<any>, ok: string, extra: Parameters<typeof run>[1] = {}) =>
    run(fn, { success: ok, reload: reloadCore, ...extra });
  const patchNode = (i: number, patch: Partial<UboNode>) =>
    setUboNodes((ns) => ns.map((n, j) => (j === i ? { ...n, ...patch } : n)));
  const patchEdge = (i: number, patch: Partial<UboEdge>) =>
    setUboEdges((es) => es.map((e, j) => (j === i ? { ...e, ...patch } : e)));
  const resolveUboGraph = () => {
    // Client-side sanity checks before the deterministic backend roll-up (same {nodes,edges}
    // contract the raw-JSON editor used — we just build it from the structured rows now).
    // Drop fully-blank scaffolding rows (an untouched "+ Add party"/"+ Add link") so they don't
    // reach the backend's @NotBlank check as an opaque 400.
    const cleanNodes = uboNodes
      .map((n) => ({ ...n, key: n.key.trim() }))
      .filter((n) => n.key !== "" || n.name.trim() !== "");
    if (cleanNodes.length === 0) { setUboError("Declare at least one party"); return; }
    const incomplete = cleanNodes.find((n) => !n.key || !n.name.trim());
    if (incomplete) { setUboError("Each party needs both a key and a name"); return; }
    const keys = cleanNodes.map((n) => n.key);
    if (new Set(keys).size !== keys.length) { setUboError("Party keys must be unique"); return; }
    const cleanEdges = uboEdges.filter((e) => e.parent || e.child);
    const dangling = cleanEdges.find((e) => !keys.includes(e.parent) || !keys.includes(e.child));
    if (dangling) { setUboError("Every ownership link must connect two declared parties"); return; }
    setUboError(null);
    const body = {
      nodes: cleanNodes,
      edges: cleanEdges.map((e) => ({ parent: e.parent, child: e.child, ownershipPct: e.ownershipPct })),
    };
    // act(...) reloads the graph after the POST, so the visual + computed effective % / UBO flags
    // refresh (and the editor re-seeds) from the freshly resolved, deterministic roll-up.
    act(() => counterparty.resolveUbo(id, body, actor), "UBO resolved");
  };
  // Generate a unique, edge-safe key from a display name (uppercased alnum), suffixing on collision.
  const uniqueKey = (name: string, existing: string[]): string => {
    const base = (name.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 10)) || "NODE";
    const set = new Set(existing);
    if (!set.has(base)) return base;
    let i = 2;
    while (set.has(`${base}${i}`)) i += 1;
    return `${base}${i}`;
  };
  // Guided add: append an owner party (reusing an existing party if the name matches) plus the
  // ownership link to the selected existing party. Whole-percent input → 0..1 fraction for the API.
  const addOwner = () => {
    const name = owner.name.trim();
    if (!name) { setOwnerError("Owner name is required"); return; }
    if (!owner.child) { setOwnerError("Select the party this owner holds a stake in"); return; }
    const pctNum = Number(owner.pct);
    if (!owner.pct || Number.isNaN(pctNum) || pctNum <= 0 || pctNum > 100) {
      setOwnerError("Ownership % must be a number between 0 and 100"); return;
    }
    let key = uboNodes.find((n) => n.name.trim().toLowerCase() === name.toLowerCase() && n.key.trim())?.key;
    if (!key) {
      key = uniqueKey(name, uboNodes.map((n) => n.key));
      setUboNodes((ns) => [...ns, { key: key as string, name, type: owner.type, country: owner.country || cp.data?.country || "", confidence: 0.9 }]);
    }
    setUboEdges((es) => [...es, { parent: key as string, child: owner.child, ownershipPct: pctNum / 100 }]);
    setOwnerError(null);
    setOwner({ name: "", type: "PERSON", country: cp.data?.country || "", child: "", pct: "" });
    notify("Owner added — click “Resolve UBO graph” to recompute effective ownership", "ok");
  };
  // DEMO DATA: injects a canned WorldCheck-shaped sample through the canonical ingest contract (no
  // external call). Labelled as demo data on screen and confirmed first; the idempotency key makes a
  // second click a recognised replay.
  const ingestFeed = () => {
    const c = cp.data;
    if (!c) return;
    const envelope = {
      source: "SANCTIONS_SCREENING", vendor: "WorldCheck", idempotencyKey: `WC-${id}-001`, payloadVersion: "2024-06",
      payload: {
        entityName: c.legalName,
        matches: [
          { list: "OFAC", name: c.legalName, score: 0.71, risk: "HIGH", fields: ["name", `country:${c.country}`] },
          { list: "PEP", name: c.legalName, score: 0.55, risk: "MEDIUM", fields: ["name"] },
        ],
      },
    };
    run(() => counterparty.ingestScreening(id, envelope, actor), {
      confirm: {
        title: "Ingest the demo vendor feed?",
        body: "This injects a canned DEMO sample (two sample matches) through the canonical screening-ingest contract. No external vendor is called. The hits it creates are real records that block sign-off until a named human dispositions them.",
        confirmLabel: "Ingest demo sample",
      },
      success: (r: any) => r?.duplicate ? "Idempotent replay — feed already ingested" : `Vendor feed ingested: ${r?.message ?? "done"}`,
      reload: hits.reload,
    });
  };

  // ---- extended-profile editing helpers (flat BorrowerProfileData) ----
  const setP = (key: string, value: unknown) => setPform((p: any) => ({ ...(p || {}), [key]: value }));
  const rowsOf = (key: string): any[] => (Array.isArray(pform?.[key]) ? pform[key] : []);
  const addRow = (key: string, blank: any) =>
    setPform((p: any) => ({ ...(p || {}), [key]: [...(Array.isArray(p?.[key]) ? p[key] : []), blank] }));
  const patchRow = (key: string, i: number, patch: any) =>
    setPform((p: any) => ({ ...(p || {}), [key]: (Array.isArray(p?.[key]) ? p[key] : []).map((r: any, j: number) => (j === i ? { ...r, ...patch } : r)) }));
  const removeRow = (key: string, i: number) =>
    setPform((p: any) => ({ ...(p || {}), [key]: (Array.isArray(p?.[key]) ? p[key] : []).filter((_: any, j: number) => j !== i) }));
  // Scalar control builders (each returns a single element so Field can clone it for a11y).
  const txt = (key: string, ph?: string) =>
    <input value={pform?.[key] ?? ""} onChange={(e) => setP(key, e.target.value)} placeholder={ph} />;
  const area = (key: string, ph?: string) =>
    <textarea rows={2} value={pform?.[key] ?? ""} onChange={(e) => setP(key, e.target.value)} placeholder={ph} />;
  const num = (key: string, ph?: string) =>
    <input type="number" value={pform?.[key] ?? ""}
      onChange={(e) => setP(key, e.target.value === "" ? undefined : Number(e.target.value))} placeholder={ph} />;
  // Integer-typed backend fields (employeeCount / yearsInBusiness / bureauScore) — coerce to a
  // whole number so a fractional entry can't 400 the whole-object PUT on Jackson Integer binding.
  const int = (key: string, ph?: string) =>
    <input type="number" step={1} value={pform?.[key] ?? ""}
      onChange={(e) => setP(key, e.target.value === "" ? undefined : Math.trunc(Number(e.target.value)))} placeholder={ph} />;
  // Date picker — calendar popup; stores the ISO YYYY-MM-DD string the backend already expects.
  const dte = (key: string) =>
    <DatePicker value={pform?.[key] ?? ""} onChange={(v) => setP(key, v || undefined)} />;
  const boolField = (key: string, label: string) => (
    <div className="ask-check">
      <label><input type="checkbox" checked={!!pform?.[key]} onChange={(e) => setP(key, e.target.checked)} /><span>{label}</span></label>
    </div>
  );
  // Deterministic code-master dropdown (CodeSelect) — replaces free-text / hardcoded selects.
  const code = (key: string, domain: string) => (
    <CodeSelect domain={domain} value={pform?.[key] ?? ""} onChange={(v) => setP(key, v || undefined)} />
  );
  const csvField = (key: string, ph?: string) => (
    <input
      value={Array.isArray(pform?.[key]) ? pform[key].join(", ") : (pform?.[key] ?? "")}
      onChange={(e) => setP(key, e.target.value.split(",").map((s) => s.trim()).filter(Boolean))}
      placeholder={ph}
    />
  );
  // AI EXTRACTS → HUMAN CONFIRMS (profile edition): upload a KYB doc; the parser's advisory
  // suggestions PRE-FILL the editable profile state. We only fill a field the parser returned
  // AND that the user hasn't already typed (never clobber). registeredAddress → an addresses[]
  // row; directors[] → keyPersons[] rows (personType DIRECTOR). Nothing is committed until the
  // human clicks Save — the completeness gate + PUT are unchanged.
  const applyExtractionToProfile = (s: any) => {
    const c = cp.data;
    setPform((prev: any) => {
      const p = { ...(prev || {}) };
      const fillIfEmpty = (k: string, v: any) => {
        if (v == null || v === "") return;
        if (p[k] == null || p[k] === "") p[k] = v;
      };
      // Statutory identifiers + constitution + contact + business fields the expanded doc-intel
      // extractor can surface — map every one it recognises (advisory; never clobbers a typed value).
      for (const k of [
        "tan", "iec", "udyamRegistration", "dunsNumber",
        "registrationAuthority", "placeOfIncorporation",
        "ownershipType", "listingStatus",
        "website", "email", "phone",
        "natureOfBusiness", "industryCode",
        "auditorFirm",
      ]) {
        fillIfEmpty(k, extractField(s, k));
      }
      // Dates go in as the ISO date the date fields and the server take; one that does not parse is left empty.
      for (const k of ["incorporationDate", "commencementDate"]) fillIfEmpty(k, toIsoDate(extractField(s, k)));
      // A count goes in as a number (documents print "1,240"); text that is not a whole number is left empty.
      { const raw = extractField(s, "employeeCount");
        const n = raw == null ? NaN : Number(String(raw).replace(/[,\s]/g, ""));
        if (Number.isInteger(n) && n >= 0) fillIfEmpty("employeeCount", n); }
      fillIfEmpty("statutoryAuditorName", extractField(s, "statutoryAuditorName") ?? extractField(s, "statutoryAuditor"));
      // registeredAddress → an addresses[] row (append; skip if the same line1 already exists).
      const addr = extractField(s, "registeredAddress");
      if (addr) {
        const rows = Array.isArray(p.addresses) ? p.addresses : [];
        if (!rows.some((r: any) => String(r?.line1 || "").trim() === String(addr).trim())) {
          p.addresses = [...rows, { addressType: "REGISTERED", line1: String(addr), line2: "", city: "", state: "", country: c?.country || "", postalCode: "", primary: rows.length === 0 }];
        }
      }
      // directors[] → keyPersons[] rows (personType DIRECTOR); dedup on name, never remove existing.
      const dirs = extractDirectors(s);
      if (dirs.length) {
        const rows = Array.isArray(p.keyPersons) ? p.keyPersons : [];
        const have = new Set(rows.map((r: any) => String(r?.name || "").trim().toLowerCase()).filter(Boolean));
        const adds = dirs
          .filter((d) => !have.has(d.name.toLowerCase()))
          .map((d) => ({ personType: "DIRECTOR", name: d.name, designation: d.designation || "", din: d.din || "", sinceDate: "", experienceYears: undefined, background: "", netWorth: undefined, pep: false }));
        if (adds.length) p.keyPersons = [...rows, ...adds];
      }
      return p;
    });
  };
  // Multi-file profile autofill: parse every selected KYB doc (Promise.allSettled), MERGE the
  // suggestions first-non-empty-wins, then run the EXISTING single-suggestion applier - so the
  // fill-if-empty "never clobber a typed value" rule and address/director mapping are unchanged.
  const handleProfileExtractMulti = async (files: File[]) => {
    if (!files.length) return;
    setExtractingProfile(true);
    try {
      const results = await Promise.allSettled(files.map((file) => counterparty.extractDoc(file, undefined, actor)));
      const ok = results
        .filter((r): r is PromiseFulfilledResult<any> => r.status === "fulfilled")
        .map((r) => r.value);
      const failed = results.length - ok.length;
      const s = mergeSuggestions(ok);
      applyExtractionToProfile(s);
      setProfileDetected(s);
      const n = ok.length;
      notify(
        s?.contentDerived
          ? `Profile fields pre-filled from ${n} document${n === 1 ? "" : "s"} - review & Save to commit${failed ? ` (${failed} could not be read)` : ""}`
          : `No fields recognised - enter the details manually${failed ? ` (${failed} could not be read)` : ""}`,
        !s?.contentDerived,
      );
    } catch (e: any) { notify(e.message, true); } finally { setExtractingProfile(false); }
  };

  // Human gate on an advisory prefill suggestion. Merges its fields into the editable profile
  // (fill-if-empty, never clobbering a typed value), persists via the audited PUT /profile write,
  // then records the human acceptance on the suggestion. Both the profile write and the accept
  // are audited; the authoritative figure path is untouched (this only fills descriptive fields).
  const applySuggestion = async (s: any) => {
    const base = pform || {};
    const merged: any = { ...base };
    for (const [k, cell] of Object.entries(s?.fields || {})) {
      const v = cell && typeof cell === "object" && !Array.isArray(cell) && "value" in (cell as any)
        ? (cell as any).value : cell;
      if (v == null || v === "") continue;
      if (merged[k] == null || merged[k] === "" || (Array.isArray(merged[k]) && merged[k].length === 0)) merged[k] = v;
    }
    const v = await counterparty.saveProfile(id, merged, actor);
    if (v?.profile) setPform(v.profile);
    await profileSuggestions.apply(s.id, actor);
    profileAsync.reload();
    onChange();
  };

  const saveProfile = () => {
    if (!pform) return;
    run(() => counterparty.saveProfile(id, pform, actor), {
      success: "Borrower profile saved",
      onDone: (v: any) => { if (v?.profile) setPform(v.profile); profileAsync.reload(); onChange(); },
    });
  };

  // ---- RM ownership. The RM of record is the deal's own RM — the only person who may withdraw its deals. It moves
  // only on an accepted transfer, and nobody decides a transfer they asked for:
  //   ASSIGN (the owner hands over → the receiving RM accepts) · CLAIM (an RM asks → the owner or an RM head accepts)
  //   REASSIGN (an RM head moves it because the owner is unavailable or has left → the receiving RM accepts).
  const ownerRows = owners.data ?? [];
  const pendingTransfer = ownerRows.find((o: any) => o.status === "PENDING");
  const isReassigner = roles.some((r) => ownPolicy.reassignRoles.includes(r));
  const isRm = roles.some(isRmRole);
  const requestTransfer = (c: any, mode: "ASSIGN" | "CLAIM" | "REASSIGN") => {
    const candidates = rmDir.rms.filter((r) => !sameActor(r, c.rmId) && !sameActor(r, actor));
    const rmField = candidates.length > 0
      ? { name: "toRm", label: "Receiving RM", kind: "select" as const, required: true, options: candidates.map((r) => ({ code: r, label: r })) }
      : { name: "toRm", label: "Receiving RM (the RM directory could not list RMs)", kind: "text" as const, required: true };
    const noteField = { name: "note", label: "Note (optional)", kind: "textarea" as const };
    const spec = mode === "ASSIGN"
      ? { title: `Hand ${c.legalName} over to another RM`, confirmLabel: "Request hand-over",
          body: `You own ${c.reference}. It stays yours until the receiving RM accepts.`, fields: [rmField, noteField] }
      : mode === "CLAIM"
      ? { title: `Claim ownership of ${c.legalName}`, confirmLabel: "Request to take over",
          body: `Owned by ${c.rmId || "nobody"}. ${c.rmId ? `${c.rmId} or an RM head` : "An RM head"} decides your claim; you cannot accept it yourself.`,
          fields: [noteField] }
      : { title: `Reassign ${c.legalName}`, confirmLabel: "Reassign", tone: "danger" as const,
          body: `For an owner who is unavailable or has left. Owned by ${c.rmId || "nobody"}; the receiving RM accepts it, so you cannot name yourself.${pendingTransfer ? " The pending transfer is replaced." : ""}`,
          fields: [rmField,
            { name: "reason", label: "Reason", kind: "select" as const, required: true,
              options: ownPolicy.reasons.map((r) => ({ code: r, label: OWNERSHIP_REASONS[r] ?? humanize(r) })) },
            noteField] };
    run((input) => initiation.requestOwnership(id, {
      toRm: mode === "CLAIM" ? actor : String(input?.toRm ?? "").trim(), mode,
      reason: mode === "REASSIGN" ? String(input?.reason ?? "") : undefined,
      note: (input?.note as string) || undefined,
    }, actor), {
      confirm: spec,
      success: (a: any) => mode === "CLAIM"
        ? `Claim requested — awaiting ${c.rmId || "an RM head"}'s decision`
        : `${mode === "ASSIGN" ? "Hand-over" : "Reassignment"} requested — awaiting ${a?.toRm}'s acceptance`,
      reload: owners.reload,
    });
  };
  // Who may decide the pending transfer (the same rule counterparty-service enforces).
  const pendingDecider = (o: any, c: any) => o.mode === "CLAIM"
    ? `${c.rmId ? `the owning RM ${c.rmId} or ` : ""}an RM head (never the claimer ${o.toRm})`
    : `the receiving RM ${o.toRm}`;
  const mayDecide = (o: any, c: any) => o.mode === "CLAIM"
    ? !sameActor(actor, o.toRm) && !sameActor(actor, o.requestedBy) && (sameActor(actor, c.rmId) || isReassigner)
    : sameActor(actor, o.toRm) && !sameActor(actor, o.requestedBy);
  const decideTransfer = (o: any, accept: boolean) => run(() => initiation.decideOwnership(o.id, accept, actor), {
    confirm: accept
      ? { title: `Accept this ownership transfer?`, confirmLabel: "Accept",
          body: `${o.toRm} becomes the owning RM, replacing ${o.fromRm || "—"}, and from then on is the one who may withdraw its deals.` }
      : { title: "Reject this ownership transfer?", tone: "danger", confirmLabel: "Reject", body: "The current owner stays. (The server records no reason for this decision.)" },
    success: accept ? `Ownership accepted — ${o.toRm} is now the owning RM` : "Ownership transfer rejected",
    reload: () => { reloadCore(); reloadCounterparties(); },
  });

  // ---- KYC / CDD / screening writes ----
  const runScreening = () => act(() => counterparty.runScreening(id, actor), "Screening run");
  const signOff = (c: any) => act(() => counterparty.verifyKyc(id, actor), "KYC verified — CDD tier signed off", {
    confirm: {
      title: `Sign off CDD for ${c.legalName}?`,
      body: channelMaker(c, "signoff")
        ? `Signs off the ${c.cddTier ?? ""} CDD tier and verifies KYC under your name. A different human than the person who adopted it as its maker must sign.`
        : `Signs off the ${c.cddTier ?? ""} CDD tier and verifies KYC under your name. A different human than the creator must sign.`,
      confirmLabel: "Sign off",
    },
  });
  const closeRel = (c: any) => act((input) => counterparty.close(id, { reason: String(input?.reason ?? "") }, actor), "Relationship closed", {
    confirm: {
      title: `Close the relationship with ${c.legalName}?`, tone: "danger", confirmLabel: "Close relationship",
      body: "A closed obligor takes no new business until it is relent under the RELEND_POLICY.",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }],
    },
  });
  const disposition = (h: any, kind: "FALSE_POSITIVE" | "ESCALATED") => act(
    (input) => counterparty.disposition(h.id, { disposition: kind, note: String(input?.note ?? "") || undefined }, actor),
    kind === "FALSE_POSITIVE" ? "Hit cleared as a false positive" : "Hit escalated to the MLRO",
    {
      confirm: kind === "FALSE_POSITIVE"
        ? {
            title: `Clear the ${h.listSource} hit as a false positive?`, confirmLabel: "Clear as false positive",
            body: "The disposition cannot be reopened.",
            fields: [{ name: "note", label: "Why is this a false positive?", kind: "textarea", required: true }],
          }
        : {
            title: `Escalate the ${h.listSource} hit to the MLRO?`, tone: "danger", confirmLabel: "Escalate",
            body: "The disposition cannot be reopened.",
            fields: [{ name: "note", label: "Note to the MLRO (optional)", kind: "textarea" }],
          },
    },
  );

  const hitCols: Col<any>[] = [
    {
      key: "listSource", header: "Source", value: (h) => h.listSource ?? "",
      render: (h) => (
        <span>
          <b>{h.listSource}</b>{" "}
          {String(h.rationaleSource ?? "").toUpperCase() === "EXTERNAL"
            ? <SourceBadge source="SCREENING VENDOR" />
            : <SimChip label="SELF-SCREENING" title="Run screening self-generates advisory hits from the counterparty's flags — a demo stand-in for a real screening vendor." />}
          {(h.matchedAttributes || []).length > 0 && <div className="small muted">{(h.matchedAttributes || []).join(", ")}</div>}
        </span>
      ),
    },
    { key: "matchedName", header: "Matched name", render: (h) => h.matchedName || "—" },
    { key: "matchScore", header: "Score", align: "right", value: (h) => h.matchScore ?? 0, render: (h) => fmt.num(h.matchScore, 2) },
    { key: "severity", header: "Severity", render: (h) => <StatusChip status={h.severity} /> },
    { key: "rationale", header: "Rationale", sortable: false, csv: false, render: (h) => <RationaleCell hit={h} onSaved={hits.reload} /> },
    {
      key: "disposition", header: "Disposition", value: (h) => h.disposition ?? "",
      render: (h) => h.disposition === "OPEN" ? (
        <div className="btnrow">
          <Button kind="subtle" size="sm" busy={busy} onClick={() => disposition(h, "FALSE_POSITIVE")}>False positive…</Button>
          <Button kind="danger" size="sm" busy={busy} onClick={() => disposition(h, "ESCALATED")}>Escalate…</Button>
        </div>
      ) : (
        <span>
          <StatusChip status={h.disposition} />
          {h.dispositionedBy && <div className="small muted">by {h.dispositionedBy}</div>}
        </span>
      ),
    },
  ];
  const rollupCols: Col<any>[] = [
    { key: "name", header: "Node", render: (n) => <span>{n.name} <span className="ref small muted">{n.nodeKey}</span></span> },
    { key: "nodeType", header: "Type" },
    {
      key: "effectiveOwnership", header: "Effective %", align: "right", value: (n) => n.effectiveOwnership ?? 0,
      render: (n) => n.nodeType === "PERSON" ? ((n.effectiveOwnership || 0) * 100).toFixed(1) + "%" : "—",
    },
    {
      key: "flags", header: "Flags", sortable: false, csv: false,
      render: (n) => (
        <span className="btnrow">
          {n.ubo && <StatusChip tone="warn" label="UBO" />}
          {n.needsReview && <StatusChip tone="bad" label="REVIEW" />}
        </span>
      ),
    },
  ];

  return (
    <AsyncState q={cp} what="the counterparty">
      {(c: any) => {
        // Completeness-driven sign-off gate (deterministic; combined with the SoD gate below).
        // Theme I: a counterparty a channel's intake created is signed off against its adopter, never its API client.
        const viaChannel = channelMaker(c, "signoff");
        const signRule = viaChannel ? "ADOPTER ≠ SIGNER" : "CREATOR ≠ SIGNER";
        const sod = viaChannel
          ? (viaChannel.adopter ? sodReason(actor, { maker: viaChannel.adopter, rule: signRule, makerRole: "adopter (maker)" })
            : notAdoptedReason(viaChannel.channel, "signs off its CDD"))
          : sodReason(actor, { maker: c.createdBy, rule: signRule, makerRole: "creator" });
        const signOffBlocked = !!completeness?.signOffBlocked;
        const labelForTab = (k: string) => {
          const t = (completeness?.tabs || []).find((x: any) => x.key === k || x.label === k);
          return t?.label || humanize(k);
        };
        const blockingLabels: string[] = (completeness?.blockingTabs || []).map(labelForTab);
        const compByKey: Record<string, any> = {};
        for (const t of (completeness?.tabs || [])) compByKey[t.key] = t;
        const currentProfileTabLabel = PROFILE_TAB_DEFS.find((d) => d.key === profileTab)?.label ?? "profile";
        // A single dot on the "Borrower profile" tab when any mandatory section is incomplete.
        const anyProfileMandatoryOpen = (completeness?.tabs || []).some((t: any) => t.mandatory && !t.complete);
        const verified = c.kycStatus === "VERIFIED";
        const signReason = verified ? "KYC is already verified"
          : sod ? sod
          : signOffBlocked ? `Complete the mandatory profile tabs before sign-off: ${blockingLabels.join(", ")}`
          : peopleReadiness.blockedReason ? peopleReadiness.blockedReason
          : null;
        const closed = c.lifecycleStatus === "CLOSED";

        const prospect = isProspect(c);
        const graphNodes: any[] = graph.data?.nodes || [];
        const graphEdges: any[] = graph.data?.edges || [];
        // Existing declared parties (keys) available as ownership targets in the guided add-owner form.
        const ownerTargets = uboNodes.filter((n) => n.key.trim()).map((n) => ({ code: n.key, label: n.name ? `${n.name} (${n.key})` : n.key }));
        const nodeKeyOptions = uboNodes.filter((n) => n.key.trim()).map((n) => ({ code: n.key, label: n.key }));
        const cpDeals = deals.filter((d: any) => d?.counterpartyRef === c.reference);
        const group = c.groupId != null ? (groupsQ.data ?? []).find((g: any) => g.id === c.groupId) : undefined;
        const hitCount = (hits.data || []).length;

        return (
          <>
            <Card title={c.legalName} sub={`${c.reference} · ${c.jurisdiction} · ${humanize(c.segment)}`}
              right={<span className="btnrow">
                {prospect && <StatusChip status="PROSPECT" tone="warn" />}
                <StatusChip status={c.kycStatus} />
              </span>}>
              <div className="row" data-ownership="">
                <span className="small">Owning RM <b>{c.rmId || "—"}</b></span>
                {sameActor(actor, c.rmId) && (
                  <GateButton kind="ghost" size="sm" busy={busy} allowed={!pendingTransfer} reason={pendingTransfer ? "A transfer is already pending" : null}
                    onClick={() => requestTransfer(c, "ASSIGN")}>Hand over…</GateButton>
                )}
                {!sameActor(actor, c.rmId) && isRm && !isReassigner && (
                  <GateButton kind="ghost" size="sm" busy={busy} allowed={!pendingTransfer} reason={pendingTransfer ? "A transfer is already pending" : null}
                    onClick={() => requestTransfer(c, "CLAIM")}>Claim ownership…</GateButton>
                )}
                {isReassigner && (
                  <GateButton kind="ghost" size="sm" busy={busy} allowed onClick={() => requestTransfer(c, "REASSIGN")}
                    title="For an owner who is unavailable or has left">Reassign…</GateButton>
                )}
              </div>
              {owners.error && <DegradedNotice source="Ownership history" error={owners.error}>pending transfers are not shown</DegradedNotice>}
              {ownPolicy.error && <DegradedNotice source="Ownership policy" error={ownPolicy.error}>the reassign action is not offered</DegradedNotice>}
              {pendingTransfer && (
                <div className="mt-8">
                  <Notice kind="gate" lane="human" laneLabel={pendingTransfer.mode === "CLAIM" ? "OWNER OR RM HEAD DECIDES" : "RECEIVING RM ACCEPTS"}
                    title={`${humanize(pendingTransfer.mode)} pending: ${pendingTransfer.fromRm || "—"} → ${pendingTransfer.toRm}`}>
                    Requested by {pendingTransfer.requestedBy} · {fmt.dateTime(pendingTransfer.requestedAt)}
                    {pendingTransfer.reason ? ` · ${OWNERSHIP_REASONS[pendingTransfer.reason] ?? humanize(pendingTransfer.reason)}` : ""}
                    {pendingTransfer.note ? ` — “${pendingTransfer.note}”` : ""}.
                    {mayDecide(pendingTransfer, c) ? (
                      <div className="btnrow mt-8">
                        <Button size="sm" busy={busy} onClick={() => decideTransfer(pendingTransfer, true)}>Accept</Button>
                        <Button size="sm" kind="ghost" busy={busy} onClick={() => decideTransfer(pendingTransfer, false)}>Reject…</Button>
                      </div>
                    ) : <> Decided by {pendingDecider(pendingTransfer, c)}.</>}
                  </Notice>
                </div>
              )}
              <div className="row mt-8">
                <NavLink kind="chip" to="deals" withoutDeal opts={{ filter: `counterparty:${c.reference}` }}>Deals ({cpDeals.length})</NavLink>
                <NavLink kind="chip" to="deals" withoutDeal opts={{ filter: `counterparty:${c.reference}`, focus: "create" }}>+ New deal for this counterparty</NavLink>
                {cpDeals[0] && <NavLink kind="chip" to="customer360" deal={cpDeals.find((d: any) => d.reference === activeRef)?.reference ?? cpDeals[0].reference}>Customer-360</NavLink>}
                <NavLink kind="chip" to="cpt" opts={{ cp: c.reference }}>Client Planning</NavLink>
                <NavLink kind="chip" to="companyintel" opts={{ cp: c.reference }}>Company Intelligence</NavLink>
                {group && <NavLink kind="chip" to="groups" opts={{ focus: `group:${group.reference}` }}>Group {group.name}</NavLink>}
                <NavLink kind="chip" to="ipnotes" opts={{ cp: c.reference }}>In-Principle Notes</NavLink>
                <NavLink kind="chip" to="sourcefeeds" opts={{ cp: c.reference }}>Source Feeds</NavLink>
                <NavLink kind="chip" to="limits" opts={{ cp: c.reference }}>Limits</NavLink>
                <NavLink kind="chip" to="collateraljourney" opts={{ cp: c.reference }}>Collateral Journey</NavLink>
                <NavLink kind="chip" to="audit" opts={{ focus: `subject:Counterparty:${c.reference}` }}>Audit trail</NavLink>
              </div>
              <div className="mt-12">
                <Tabs active={tab} onChange={setTab} tabs={[
                  { key: "kyc", label: "KYC & CDD" },
                  { key: "profile", label: <>Borrower profile{anyProfileMandatoryOpen && <span aria-label="mandatory sections incomplete"> ●</span>}</> },
                  { key: "suggestions", label: "Suggestions" },
                  { key: "screening", label: `Screening${hitCount ? ` · ${hitCount}` : ""}` },
                  { key: "ubo", label: "UBO graph" },
                  { key: "people", label: "People" },
                  { key: "external-ratings", label: "External ratings" },
                  { key: "lifecycle", label: "Lifecycle" },
                  { key: "fetch", label: "Data fetch" },
                  { key: "documents", label: "Documents" },
                  { key: "external-data", label: "External data" },
                ]} />
              </div>
              {unknownTab && <div className="mt-8"><Notice kind="warn">Section “{unknownTab}” not found — showing {humanize(tab)}.</Notice></div>}
            </Card>

            <div role="tabpanel" id={`tabpanel-${tab}`} aria-labelledby={`tab-${tab}`} className="stack">
              {tab === "kyc" && (
                <Card title="KYC & CDD" right={<HumanBadge label={`SoD · ${signRule}`} />}>
                  <KeyValue items={[
                    ["Record type", `${prospect ? "Prospect (draft lead)" : "Obligor"} · ${humanize(c.lifecycleStatus)}`],
                    ["CDD tier", (
                      <span className="row gap-6">
                        <b>{c.cddTier ?? "—"}</b>
                        <DeterministicBadge label="CDD TIER · DETERMINISTIC" />
                        <InfoDot text="CDD tier is derived deterministically from the jurisdiction's CDD_TIERS rule pack (ENHANCED/SIMPLIFIED triggers, configurable via maker-checker). It never moves an authoritative figure." />
                      </span>
                    )],
                    ["KYC status", <StatusChip status={c.kycStatus} />],
                    ["Re-KYC due", fmt.date(c.reKycDueDate)],
                    ["Sector", humanize(c.sector) || "—"],
                    ["Country", c.country || "—"],
                    ["Created by", c.createdBy || c.rmId || "—"],
                    ["Verified by", c.verifiedBy || "—"],
                  ]} />
                  {prospect ? (
                    <ProspectActions id={id} c={c} onDone={reloadCore} />
                  ) : (
                    <>
                      <div className="mt-12">
                        {viaChannel ? (
                          <Notice kind="gate" lane="human" laneLabel="NAMED HUMAN DECIDES">
                            Final CDD risk-tier sign-off is a named-human action: it needs a different human than the
                            person who adopted it as its maker ({viaChannel.adopter || "not adopted yet"}) (segregation
                            of duties) and is blocked while any screening hit ≥ MEDIUM is open.
                          </Notice>
                        ) : (
                          <Notice kind="gate" lane="human" laneLabel="NAMED HUMAN DECIDES">
                            Final CDD risk-tier sign-off is a named-human action: it needs a different human than the
                            creator (segregation of duties) and is blocked while any screening hit ≥ MEDIUM is open.
                          </Notice>
                        )}
                      </div>
                      <div className="btnrow mt-12">
                        <Button kind="subtle" busy={busy} onClick={() => { setTab("screening"); runScreening(); }}>Run screening</Button>
                        <GateButton kind="ghost" allowed={!signReason} reason={signReason} busy={busy} onClick={() => signOff(c)}>
                          Sign off CDD / Verify KYC
                        </GateButton>
                        <Button kind="danger" busy={busy} disabled={closed} onClick={() => closeRel(c)}>
                          {closed ? "Closed" : "Close relationship…"}
                        </Button>
                      </div>
                      {refusal && <div className="mt-8"><RefusalNotice message={refusal} rule={signRule} /></div>}
                    </>
                  )}
                </Card>
              )}

              {tab === "screening" && (
                <Card title="Screening" sub="Disposition is a named-human action (no auto-clear ≥ SEVERE)."
                  right={<HumanBadge label="NAMED HUMAN DECIDES" />}>
                  <div className="btnrow">
                    <Button kind="subtle" busy={busy} onClick={runScreening}>Run screening</Button>
                    <SimChip label="SELF-SCREENING" title="Run screening self-generates advisory hits from the counterparty's flags — a demo stand-in for a real screening vendor. Ingest a vendor feed for the vendor path." />
                    <Button kind="subtle" busy={busy} onClick={ingestFeed}>Ingest vendor feed…</Button>
                    <SimChip label="DEMO DATA" title="Injects a canned WorldCheck-shaped sample via the canonical ingest contract; no external call." />
                  </div>
                  <div className="prov-chips mt-8">
                    <DeterministicBadge label="MATCH SCORE · DETERMINISTIC" />
                    <span className="small muted">Scores and severities are the matcher's (self-screening) or the vendor's (vendor feed); every disposition is a named human's.</span>
                  </div>
                  <div className="mt-12">
                    <AsyncState q={hits} what="screening hits" isEmpty={(d) => d.length === 0}
                      empty={{ glyph: "◎", title: "No screening hits", sub: "Run screening, or ingest a vendor feed." }}>
                      {(rows) => <DataTable id="cp-screening-hits" columns={hitCols} rows={rows} rowKey={(h) => String(h.id)}
                        initialPageSize={10} initialSort={{ key: "id", dir: "desc" }} />}
                    </AsyncState>
                  </div>
                  {refusal && <div className="mt-8"><RefusalNotice message={refusal} /></div>}
                </Card>
              )}

              {tab === "ubo" && (
                <Card title="UBO graph"
                  sub="Effective ownership via path multiplication; UBO flagged by the server at the active CDD rule pack's threshold; low-confidence routed to review."
                  right={<DeterministicBadge label="DETERMINISTIC ROLL-UP" />}>
                  <div className="prov-chips">
                    <span className="small muted">The graph is the ownership structure you declare below — not pulled from any registry. The backend runs a deterministic roll-up on it.</span>
                    {/* The last resolve's narrative, badged from the graph's own narrativeLlmDrafted flag
                        (the UBO_RESOLVED event's modelCall) — NOT STATED when the API states none. */}
                    <span className="row gap-6"><span className="small">Resolution narrative</span>{" "}
                      <ProvenanceBadge modelDrafted={uboNarrativeDrafted} aiLabel="AI NARRATIVE · advisory" engineLabel="DETERMINISTIC TEMPLATE" />
                    </span>
                  </div>
                  {graph.data?.narrative && (
                    <div className="small mt-8" data-ubo-narrative={uboNarrativeDrafted === undefined ? "not-stated" : uboNarrativeDrafted ? "model" : "template"}>
                      {graph.data.narrative}
                      {graph.data.narrativeAt && <span className="muted"> · {fmt.dateTime(graph.data.narrativeAt)}</span>}
                    </div>
                  )}

                  {/* Visual ownership graph — the deterministic computed structure (centerpiece). */}
                  <div className="mt-12">
                    <AsyncState q={graph} what="the ownership graph" notFoundIsEmpty isEmpty={(g) => !(g?.nodes?.length)}
                      empty={{ glyph: "◔", title: "No resolved ownership graph yet", sub: "Declare the ownership structure below and click “Resolve UBO graph” to compute effective ownership deterministically." }}>
                      {() => (
                        <>
                          <UboGraphView nodes={graphNodes} edges={graphEdges} threshold={{
                            fraction: graph.data?.uboThreshold, pct: graph.data?.uboThresholdPct,
                            source: graph.data?.uboThresholdSource, jurisdiction: graph.data?.jurisdiction,
                          }} classification={{
                            fraction: graph.data?.classifiedThreshold, pct: graph.data?.classifiedThresholdPct,
                            source: graph.data?.classifiedThresholdSource, jurisdiction: graph.data?.classifiedJurisdiction,
                            at: graph.data?.classifiedAt, basis: graph.data?.classificationBasis,
                            changed: graph.data?.thresholdChangedSinceResolve, note: graph.data?.classificationNote,
                          }} />
                          <div className="prov-chips ubo-legend mt-8">
                            <span className="ubo-tag t-root">ROOT</span>
                            <span className="ubo-tag t-entity">ENTITY</span>
                            <span className="ubo-tag t-person">PERSON</span>
                            <span className="ubo-tag ubo">UBO</span>
                            <span className="ubo-tag review">REVIEW</span>
                          </div>
                          <div className="mt-12">
                            <DataTable minimal id="cp-ubo-rollup" columns={rollupCols} rows={graphNodes} rowKey={(n) => String(n.nodeKey)} />
                          </div>
                        </>
                      )}
                    </AsyncState>
                  </div>

                  <div className="flexbetween mt-16">
                    <b>Declare ownership structure</b>
                    <span className="sub"><SimChip label="DEMO DATA" title="Placeholder ownership structure to edit — not real data." /> edit before resolving</span>
                  </div>
                  <Panel title={<>Add an owner <InfoDot text="Add a person or entity and the existing party it holds a stake in. This appends a party (if the name is new) and an ownership link; click Resolve to recompute effective ownership deterministically." /></>}>
                    <div className="form-grid">
                      <Field label="Owner name" error={ownerError && !owner.name.trim() ? ownerError : null}>
                        <input value={owner.name} onChange={(e) => setOwner({ ...owner, name: e.target.value })} placeholder="Person or entity name" />
                      </Field>
                      <Field label="Type">
                        <Select value={owner.type} onChange={(v) => setOwner({ ...owner, type: (v as "PERSON" | "ENTITY") || "PERSON" })}
                          autoSingle={false} options={[{ code: "PERSON", label: "Person" }, { code: "ENTITY", label: "Entity" }]} ariaLabel="Owner type" />
                      </Field>
                      <Field label="Country">
                        <CodeSelect domain="COUNTRY" value={owner.country} onChange={(v) => setOwner({ ...owner, country: v })} placeholder="— choose —" />
                      </Field>
                      <Field label="Owns (existing party)" hint="The declared party this owner holds a stake in"
                        error={ownerError && owner.name.trim() && !owner.child ? ownerError : null}>
                        <Select value={owner.child} onChange={(v) => setOwner({ ...owner, child: v })}
                          autoSingle={false} placeholder="— select party —" options={ownerTargets} ariaLabel="Owned party" />
                      </Field>
                      <Field label="Ownership %" hint="0–100 (stored as a fraction)"
                        error={ownerError && owner.name.trim() && owner.child ? ownerError : null}>
                        <input type="number" min={0} max={100} step={1} value={owner.pct}
                          onChange={(e) => setOwner({ ...owner, pct: e.target.value })} placeholder="e.g. 60" />
                      </Field>
                    </div>
                    <div className="btnrow">
                      <Button kind="subtle" onClick={addOwner}>+ Add owner</Button>
                    </div>
                  </Panel>

                  {/* Advanced power-user editor: the raw parties + links tables. */}
                  <details className="ubo-advanced mt-12">
                    <summary>Advanced (edit raw parties &amp; links)</summary>
                    <div className="sub mt-8">
                      Parties
                      <InfoDot text="Every party in the ownership chain: the counterparty itself (ROOT), intermediate holding entities (ENTITY) and natural-person promoters (PERSON). Confidence 0–1 is how certain the declared identity is; low-confidence persons are routed to review." />
                    </div>
                    <TableScroll>
                      {/* ui-contract: allow raw-table — the UBO parties editor (contract §8.1 a) */}
                      <table className="ubo-edit">
                        <thead><tr><th>Key</th><th>Name</th><th>Type</th><th>Country</th><th className="num">Confidence</th><th aria-label="remove" /></tr></thead>
                        <tbody>
                          {uboNodes.map((n, i) => (
                            <tr key={i}>
                              <td><input value={n.key} aria-label="Party key" onChange={(e) => patchNode(i, { key: e.target.value.replace(/\s+/g, "") })} placeholder="KEY" /></td>
                              <td><input value={n.name} aria-label="Party name" onChange={(e) => patchNode(i, { name: e.target.value })} placeholder="Legal / person name" /></td>
                              <td>
                                <Select value={n.type} onChange={(v) => patchNode(i, { type: (v || "PERSON") as UboNode["type"] })} autoSingle={false}
                                  options={["ROOT", "ENTITY", "PERSON"]} ariaLabel="Party type" />
                              </td>
                              <td><input value={n.country} aria-label="Party country" onChange={(e) => patchNode(i, { country: e.target.value })} placeholder="Country code" /></td>
                              <td className="num"><input type="number" min={0} max={1} step={0.05} value={n.confidence} aria-label="Confidence"
                                onChange={(e) => patchNode(i, { confidence: Number(e.target.value) })} /></td>
                              <td><Button kind="subtle" size="sm" className="iconbtn" ariaLabel="Remove party"
                                onClick={() => { setUboNodes((ns) => ns.filter((_, j) => j !== i)); }}>✕</Button></td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </TableScroll>
                    <Button kind="subtle" onClick={() => setUboNodes((ns) => [...ns, { key: "", name: "", type: "PERSON", country: c.country || "", confidence: 0.9 }])}>+ Add party</Button>

                    <div className="sub mt-16">
                      Ownership links
                      <InfoDot text="A directed “parent owns child” link with the ownership fraction (0–1, e.g. 0.6 = 60%). Effective ownership is the deterministic product of fractions along every path to a party; the server flags a UBO at the active CDD rule pack's threshold." />
                    </div>
                    <TableScroll>
                      {/* ui-contract: allow raw-table — the UBO ownership-links editor (contract §8.1 a) */}
                      <table className="ubo-edit">
                        <thead><tr><th>Parent (owner)</th><th>Child (owned)</th><th className="num">Ownership</th><th aria-label="remove" /></tr></thead>
                        <tbody>
                          {uboEdges.map((ed, i) => (
                            <tr key={i}>
                              <td>
                                <Select value={ed.parent} onChange={(v) => patchEdge(i, { parent: v })} placeholder="— select —"
                                  autoSingle={false} options={nodeKeyOptions} ariaLabel="Parent party" />
                              </td>
                              <td>
                                <Select value={ed.child} onChange={(v) => patchEdge(i, { child: v })} placeholder="— select —"
                                  autoSingle={false} options={nodeKeyOptions} ariaLabel="Child party" />
                              </td>
                              <td className="num"><input type="number" min={0} max={1} step={0.05} value={ed.ownershipPct} aria-label="Ownership fraction"
                                onChange={(e) => patchEdge(i, { ownershipPct: Number(e.target.value) })} /></td>
                              <td><Button kind="subtle" size="sm" className="iconbtn" ariaLabel="Remove link"
                                onClick={() => { setUboEdges((es) => es.filter((_, j) => j !== i)); }}>✕</Button></td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </TableScroll>
                    <Button kind="subtle" onClick={() => setUboEdges((es) => [...es, { parent: "", child: "", ownershipPct: 0 }])}>+ Add link</Button>
                  </details>

                  {uboError && <div className="mt-12"><Notice kind="err">{uboError}</Notice></div>}
                  <div className="btnrow mt-12">
                    <Button busy={busy} onClick={resolveUboGraph}>Resolve UBO graph</Button>
                  </div>
                </Card>
              )}

              {tab === "profile" && (
                <Card title="Borrower profile" right={<DeterministicBadge label="COMPLETENESS · DETERMINISTIC" />}>
                  <ProfileMeter completeness={completeness} />
                  {/* PARSER EXTRACTS → HUMAN CONFIRMS: the deterministic DocFieldExtractionService
                      parser (no LlmClient, audit.engine) pre-fills the editable state only; the
                      human reviews and clicks Save. Fields already typed are never clobbered. */}
                  <Panel title="Autofill profile from a document"
                    right={<MultiFileInput
                      accept=".pdf,.txt,.csv,.md,application/pdf,text/plain"
                      disabled={extractingProfile}
                      buttonLabel={extractingProfile ? "Extracting..." : "Choose documents"}
                      ariaLabel="Autofill profile documents"
                      onChange={(files) => { if (files.length) handleProfileExtractMulti(files); }}
                    />}>
                    <GovFlow lane="det" ai="PARSER EXTRACTS" human="HUMAN CONFIRMS" note="KYB doc · advisory · editable · nothing auto-committed" />
                    <div className="sub mt-4">
                      Upload one or more KYB documents (PDF or text). The parser suggests identity,
                      constitution, contact and management fields - including the registered address
                      (added as an address row) and directors (added as key persons), merged
                      first-non-empty-wins. Review and Save to commit.
                    </div>
                    {profileDetected && (() => {
                      // Advisory chips for values with NO profile field to fill (e.g. PAN / LEI) —
                      // shown for the human's awareness only; not stored anywhere.
                      const chips: { k: string; label: string; v: string }[] = [];
                      const push = (k: string, label: string) => {
                        const v = extractField(profileDetected, k);
                        if (v != null && v !== "") chips.push({ k, label, v: suggestionText(v, k) });
                      };
                      push("pan", "PAN"); push("lei", "LEI");
                      if (chips.length === 0) return null;
                      return (
                        <div className="prov-chips mt-8">
                          <DeterministicBadge label="ALSO DETECTED · advisory (no profile field)" />
                          {chips.map((x) => <span key={x.k} className="prov-chip" title={x.v}>{x.label} · {x.v}</span>)}
                        </div>
                      );
                    })()}
                  </Panel>
                  <div className="mt-12">
                    <Tabs
                      active={profileTab} onChange={setProfileTab}
                      tabs={PROFILE_TAB_DEFS.map((d) => ({
                        key: d.key,
                        label: <ProfileTabLabel base={d.label} t={compByKey[d.key]} />,
                      }))}
                    />
                  </div>
                  {profileAsync.error ? <ErrorState what="the borrower profile" error={profileAsync.error} status={profileAsync.errorStatus} onRetry={profileAsync.reload} /> : !pform ? <LoadingState label="Loading the borrower profile" /> : (
                    <div role="tabpanel" id={`tabpanel-${profileTab}`} aria-labelledby={`tab-${profileTab}`} className="mt-12">
                      {profileTab === "constitution" && (
                        <div className="form-grid">
                          {PF("constitution", "incorporationDate", "Incorporation date", dte("incorporationDate"))}
                          {PF("constitution", "commencementDate", "Commencement date", dte("commencementDate"))}
                          {PF("constitution", "registrationAuthority", "Registration authority", txt("registrationAuthority"))}
                          {PF("constitution", "placeOfIncorporation", "Place of incorporation", txt("placeOfIncorporation"))}
                          {PF("constitution", "ownershipType", "Ownership type", code("ownershipType", "OWNERSHIP_TYPE"))}
                          {PF("constitution", "listingStatus", "Listing status", code("listingStatus", "LISTING_STATUS"))}
                          {PF("constitution", "stockExchange", "Stock exchange", txt("stockExchange"))}
                          {PF("constitution", "stockTicker", "Stock ticker", txt("stockTicker"))}
                          {PF("constitution", "marketCap", "Market cap", num("marketCap"))}
                          {PF("constitution", "employeeCount", "Employee count", int("employeeCount"))}
                          {PF("constitution", "tan", "TAN", txt("tan"))}
                          {PF("constitution", "iec", "IEC", txt("iec"))}
                          {PF("constitution", "udyamRegistration", "Udyam registration", txt("udyamRegistration"))}
                          {PF("constitution", "dunsNumber", "DUNS number", txt("dunsNumber"))}
                          {PF("constitution", "epfNumber", "EPF number", txt("epfNumber"))}
                          {PF("constitution", "esicNumber", "ESIC number", txt("esicNumber"))}
                          {PF("constitution", "swiftBic", "SWIFT / BIC", txt("swiftBic"))}
                          {PF("constitution", "regulatoryLicenceNo", "Regulatory licence no", txt("regulatoryLicenceNo"))}
                        </div>
                      )}

                      {profileTab === "addresses" && (
                        <>
                          <div className="form-grid">
                            {PF("addresses", "phone", "Phone", txt("phone"))}
                            {PF("addresses", "email", "Email", txt("email"))}
                            {PF("addresses", "website", "Website", txt("website"))}
                          </div>
                          {!isHidden("addresses", "addresses") && (
                            <>
                              <div className="sub mt-12">Addresses{reqMark("addresses", "addresses")}</div>
                              <RecordTable
                                rows={rowsOf("addresses")}
                                specs={[
                                  { key: "addressType", header: "Type", kind: "code", domain: "ADDRESS_TYPE" },
                                  { key: "line1", header: "Line 1" },
                                  { key: "line2", header: "Line 2" },
                                  { key: "city", header: "City" },
                                  { key: "state", header: "State" },
                                  { key: "country", header: "Country", kind: "code", domain: "COUNTRY" },
                                  { key: "postalCode", header: "Postal" },
                                  { key: "primary", header: "Primary", kind: "bool" },
                                ]}
                                onAdd={() => addRow("addresses", { addressType: "", line1: "", line2: "", city: "", state: "", country: c.country || "", postalCode: "", primary: false })}
                                onPatch={(i, patch) => patchRow("addresses", i, patch)}
                                onRemove={(i) => removeRow("addresses", i)}
                                addLabel="+ Add address"
                              />
                            </>
                          )}
                        </>
                      )}

                      {profileTab === "business" && (
                        <div className="form-grid">
                          {PF("business", "industryCodeType", "Industry code type", code("industryCodeType", "INDUSTRY_CODE_TYPE"))}
                          {PF("business", "industryCode", "Industry code", txt("industryCode"))}
                          {PF("business", "natureOfBusiness", "Nature of business", area("natureOfBusiness"))}
                          {PF("business", "productsServices", "Products / services", area("productsServices"))}
                          {PF("business", "yearsInBusiness", "Years in business", int("yearsInBusiness"))}
                          {PF("business", "installedCapacity", "Installed capacity", txt("installedCapacity"))}
                          {PF("business", "capacityUtilisationPct", "Capacity utilisation %", num("capacityUtilisationPct"))}
                          {PF("business", "exportPct", "Export %", num("exportPct"))}
                          {PF("business", "keyCustomers", "Key customers", csvField("keyCustomers"), "comma-separated")}
                          {PF("business", "keySuppliers", "Key suppliers", csvField("keySuppliers"), "comma-separated")}
                        </div>
                      )}

                      {profileTab === "management" && (
                        <>
                          {!isHidden("management", "keyPersons") && (
                            <>
                              <div className="sub">Key persons (directors · promoters · KMP){reqMark("management", "keyPersons")}</div>
                              <RecordTable
                                rows={rowsOf("keyPersons")}
                                specs={[
                                  { key: "personType", header: "Type", kind: "code", domain: "PERSON_TYPE" },
                                  { key: "name", header: "Name" },
                                  { key: "designation", header: "Designation" },
                                  { key: "din", header: "DIN" },
                                  { key: "sinceDate", header: "Since", kind: "date" },
                                  { key: "experienceYears", header: "Exp (yrs)", kind: "number" },
                                  { key: "background", header: "Background" },
                                  { key: "netWorth", header: "Net worth", kind: "number" },
                                  { key: "pep", header: "PEP", kind: "bool" },
                                ]}
                                onAdd={() => addRow("keyPersons", { personType: "DIRECTOR", name: "", designation: "", din: "", sinceDate: "", experienceYears: undefined, background: "", netWorth: undefined, pep: false })}
                                onPatch={(i, patch) => patchRow("keyPersons", i, patch)}
                                onRemove={(i) => removeRow("keyPersons", i)}
                                addLabel="+ Add person"
                              />
                            </>
                          )}
                          <div className="form-grid mt-12">
                            {PF("management", "statutoryAuditorName", "Statutory auditor name", txt("statutoryAuditorName"))}
                            {PF("management", "auditorFirm", "Auditor firm", txt("auditorFirm"))}
                            {PF("management", "auditorSince", "Auditor since", dte("auditorSince"))}
                            {PF("management", "auditQualificationNote", "Audit qualification note", area("auditQualificationNote"))}
                          </div>
                          <div className="mt-8">{PBool("management", "lastAuditQualified", "Last audit qualified")}</div>
                        </>
                      )}

                      {profileTab === "ownership" && (
                        <>
                          {!isHidden("ownership", "shareholding") && (
                            <>
                              <div className="sub">Shareholding pattern{reqMark("ownership", "shareholding")}</div>
                              <RecordTable
                                rows={rowsOf("shareholding")}
                                specs={[
                                  { key: "holderCategory", header: "Category", kind: "code", domain: "HOLDER_CATEGORY" },
                                  { key: "holderName", header: "Holder" },
                                  { key: "percentage", header: "%", kind: "number" },
                                  { key: "pledgedPercentage", header: "Pledged %", kind: "number" },
                                ]}
                                onAdd={() => addRow("shareholding", { holderCategory: "PROMOTER", holderName: "", percentage: undefined, pledgedPercentage: undefined })}
                                onPatch={(i, patch) => patchRow("shareholding", i, patch)}
                                onRemove={(i) => removeRow("shareholding", i)}
                                addLabel="+ Add shareholder"
                              />
                            </>
                          )}
                          {!isHidden("ownership", "associates") && (
                            <>
                              <div className="sub mt-16">Associates &amp; group entities{reqMark("ownership", "associates")}</div>
                              <RecordTable
                                rows={rowsOf("associates")}
                                specs={[
                                  { key: "name", header: "Name" },
                                  { key: "relationshipType", header: "Relationship", kind: "code", domain: "RELATIONSHIP_TYPE" },
                                  { key: "stakePct", header: "Stake %", kind: "number" },
                                  { key: "country", header: "Country", kind: "code", domain: "COUNTRY" },
                                  { key: "hasExposure", header: "Exposure", kind: "bool" },
                                  { key: "notes", header: "Notes" },
                                ]}
                                onAdd={() => addRow("associates", { name: "", relationshipType: "SUBSIDIARY", stakePct: undefined, country: "", hasExposure: false, notes: "" })}
                                onPatch={(i, patch) => patchRow("associates", i, patch)}
                                onRemove={(i) => removeRow("associates", i)}
                                addLabel="+ Add associate"
                              />
                            </>
                          )}
                        </>
                      )}

                      {profileTab === "banking" && (
                        <>
                          <div className="form-grid">
                            {PF("banking", "bankingArrangement", "Banking arrangement", code("bankingArrangement", "BANKING_ARRANGEMENT"))}
                            {PF("banking", "leadBank", "Lead bank", txt("leadBank"))}
                            {PF("banking", "dealingSince", "Dealing since", dte("dealingSince"))}
                            {PF("banking", "accountConductSummary", "Account conduct summary", area("accountConductSummary"))}
                          </div>
                          {!isHidden("banking", "existingFacilities") && (
                            <>
                              <div className="sub mt-12">Existing facilities (other lenders){reqMark("banking", "existingFacilities")}</div>
                              <RecordTable
                                rows={rowsOf("existingFacilities")}
                                specs={[
                                  { key: "lenderName", header: "Lender" },
                                  { key: "facilityType", header: "Type", kind: "code", domain: "FACILITY_TYPE" },
                                  { key: "sanctionedLimit", header: "Sanctioned", kind: "number" },
                                  { key: "outstanding", header: "Outstanding", kind: "number" },
                                  { key: "security", header: "Security" },
                                  { key: "conduct", header: "Conduct" },
                                  { key: "asOfDate", header: "As of", kind: "date" },
                                ]}
                                onAdd={() => addRow("existingFacilities", { lenderName: "", facilityType: "", sanctionedLimit: undefined, outstanding: undefined, security: "", conduct: "", asOfDate: "" })}
                                onPatch={(i, patch) => patchRow("existingFacilities", i, patch)}
                                onRemove={(i) => removeRow("existingFacilities", i)}
                                addLabel="+ Add facility"
                              />
                            </>
                          )}
                          <div className="form-grid mt-12">
                            {PF("banking", "bureauName", "Bureau name", code("bureauName", "BUREAU_NAME"))}
                            {PF("banking", "bureauScore", "Bureau score", int("bureauScore"))}
                            {PF("banking", "bureauReportDate", "Bureau report date", dte("bureauReportDate"))}
                            {PF("banking", "defaulterStatus", "Defaulter status", code("defaulterStatus", "DEFAULTER_STATUS"))}
                          </div>
                          {!isHidden("banking", "externalRatings") && (
                            <>
                              <div className="sub mt-12">External ratings{reqMark("banking", "externalRatings")}</div>
                              <RecordTable
                                rows={rowsOf("externalRatings")}
                                specs={[
                                  { key: "agency", header: "Agency", kind: "code", domain: "RATING_AGENCY" },
                                  { key: "rating", header: "Rating", kind: "code", domain: "GRADE_SCALE" },
                                  { key: "outlook", header: "Outlook", kind: "code", domain: "RATING_OUTLOOK" },
                                  { key: "ratedInstrument", header: "Instrument" },
                                  { key: "ratingDate", header: "Date", kind: "date" },
                                ]}
                                onAdd={() => addRow("externalRatings", { agency: "CRISIL", rating: "", outlook: "", ratedInstrument: "", ratingDate: "" })}
                                onPatch={(i, patch) => patchRow("externalRatings", i, patch)}
                                onRemove={(i) => removeRow("externalRatings", i)}
                                addLabel="+ Add rating"
                              />
                            </>
                          )}
                          <div className="form-grid mt-12">
                            {PF("banking", "pendingLitigation", "Pending litigation", area("pendingLitigation"))}
                          </div>
                          <div className="btnrow mt-8">
                            {PBool("banking", "willfulDefaulter", "Wilful defaulter")}
                            {PBool("banking", "crilcReported", "CRILC reported")}
                            {PBool("banking", "statutoryDuesDefault", "Statutory dues default")}
                          </div>
                        </>
                      )}

                      {profileTab === "compliance" && (
                        <>
                          <div className="form-grid">
                            {PF("compliance", "fatcaStatus", "FATCA status", code("fatcaStatus", "FATCA_STATUS"))}
                            {PF("compliance", "crsStatus", "CRS status", code("crsStatus", "CRS_STATUS"))}
                            {PF("compliance", "taxResidencyCountry", "Tax residency country", code("taxResidencyCountry", "COUNTRY"))}
                            {PF("compliance", "msmeCategory", "MSME category", code("msmeCategory", "MSME_CATEGORY"))}
                            {PF("compliance", "prioritySectorCategory", "Priority-sector category", code("prioritySectorCategory", "PRIORITY_SECTOR_CATEGORY"))}
                            {PF("compliance", "customerRiskCategory", "Customer risk category", code("customerRiskCategory", "CUSTOMER_RISK_CATEGORY"))}
                          </div>
                          <div className="btnrow mt-8">
                            {PBool("compliance", "prioritySector", "Priority sector")}
                            {PBool("compliance", "relatedPartyLending", "Related-party lending")}
                          </div>
                        </>
                      )}
                      <div className="btnrow mt-12">
                        <Button onClick={saveProfile} busy={busy}>Save {currentProfileTabLabel}</Button>
                        <span className="sub">Saves the full borrower profile · deterministic completeness, no AI in this path.</span>
                      </div>
                    </div>
                  )}
                </Card>
              )}

              {tab === "suggestions" && <ProfileSuggestions reference={c.reference} onAccept={applySuggestion} />}
              {tab === "external-ratings" && <CounterpartyExternalRatings cpRef={c.reference} />}
              {tab === "people" && <IndividualsPanel cpId={id} />}
              {tab === "lifecycle" && <CounterpartyLifecycle id={id} c={c} onChange={reloadCore} />}
              {tab === "fetch" && <AutoFetch id={id} />}
              {tab === "documents" && <DocumentsSection reference={c.reference} />}
              {tab === "external-data" && <ExternalDataPanel cpId={id} cpRef={c.reference} />}
            </div>
          </>
        );
      }}
    </AsyncState>
  );
}

/** The ownership chip in the page header status: the owning RM of the counterparty in context. */
function OwnerChip({ cp }: { cp: any }) {
  if (!cp?.rmId) return null;
  return <StatusChip tone="neutral" label={`RM · ${cp.rmId}`} title="Owning relationship manager" />;
}

export default function Counterparties() {
  const ctx = useApp();
  const { cp } = useCounterparty();
  const { run } = useAction();
  const segments = useCodes("SEGMENT");
  const sectors = useCodes("SECTOR");
  const countries = useCodes("COUNTRY");
  const jur = useOnboardingJurisdictions();
  const [creating, setCreating] = useState(false);
  const [pulling, setPulling] = useState(false);

  // A counterparty created or pulled here becomes the counterparty in context (ctx.cp), carried to
  // Client Planning, Limits, Source Feeds, Collateral Journey and In-Principle Notes.
  const select = (reference?: string) => {
    if (!reference) return;
    reloadCounterparties();
    ctx.setCounterparty(reference);
  };
  const sweep = () => run(() => counterparty.reKycSweep(undefined, ctx.actor), {
    confirm: {
      title: "Run the re-KYC sweep across the book?",
      body: "A book-wide, deterministic sweep: every counterparty whose re-KYC date has passed is flagged RE_KYC_DUE. It moves no figure of record.",
      confirmLabel: "Run sweep",
    },
    success: (r: any) => `Re-KYC sweep: ${r?.flagged ?? 0} of ${r?.scanned ?? 0} flagged`,
    reload: reloadCounterparties,
  });

  return (
    <div className="grid">
      <PageHeader
        lanes={["ai", "human", "det", "source"]}
        context="counterparty"
        status={<OwnerChip cp={cp} />}
        actions={<>
          <Button onClick={() => setCreating(true)}>+ New counterparty</Button>
          <QuickCreate
            buttonLabel="Quick create"
            buttonKind="subtle"
            title="Quick-onboard a counterparty"
            sub="Fast path for a low-risk obligor. Use + New counterparty for the full form with risk flags."
            fields={[
              { name: "legalName", label: "Legal name", required: true, placeholder: "e.g. Meridian Steel Ltd" },
              { name: "segment", label: "Segment", type: "select", required: true, options: segments.map((s) => ({ value: s.code, label: s.label })) },
              { name: "jurisdiction", label: "Jurisdiction", type: "select", required: true, options: jur.options.map((j) => ({ value: j.code, label: j.label })) },
              { name: "sector", label: "Sector", type: "select", options: sectors.map((s) => ({ value: s.code, label: s.label })) },
              { name: "country", label: "Country", type: "select", options: countries.map((s) => ({ value: s.code, label: s.label })) },
            ]}
            submitLabel="Onboard"
            onSubmit={async (v) => {
              const created = await counterparty.create({
                legalName: v.legalName.trim(), jurisdiction: v.jurisdiction, segment: v.segment,
                sector: v.sector || undefined, country: v.country || undefined,
                listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false,
                highRiskJurisdiction: false, complexOwnership: false,
              }, ctx.actor);
              ctx.notify(`Onboarded ${created.legalName} · CDD ${created.cddTier}`, "ok");
              select(created.reference);
            }}
          />
          <Button kind="subtle" onClick={() => setPulling(true)}>Pull from CRM</Button>
          <Button kind="ghost" onClick={sweep}>Run re-KYC sweep</Button>
          <ReassignBook />
        </>}
      />
      <OwnershipInbox />
      {jur.error && <DegradedNotice source="Jurisdictions" error={jur.error}>new counterparties cannot pick a jurisdiction until config is reachable</DegradedNotice>}

      <RequireCounterparty title="Select a counterparty to open its profile"
        sub="Pick one in the Counterparty picker above, or use + New counterparty to onboard an obligor — KYC/KYB, CDD tiering, UBO graph, screening, external ratings and the lifecycle live inside.">
        {(_ref, c) => <Detail key={c.id} id={Number(c.id)} onChange={() => reloadCounterparties()} />}
      </RequireCounterparty>

      {creating && (
        <CreateForm
          onClose={() => setCreating(false)}
          onDone={(created) => { setCreating(false); select(created?.reference); }}
        />
      )}
      {pulling && (
        <PullBorrowerForm
          onClose={() => setPulling(false)}
          onDone={(r) => select(r?.counterpartyRef)}
        />
      )}
    </div>
  );
}

/** The ownership policy as counterparty-service states it: who may reassign, and the reasons. */
function useOwnershipPolicy(): { reassignRoles: string[]; reasons: string[]; error: string | null } {
  const q = useAsync(() => initiation.ownershipPolicy(), []);
  return {
    reassignRoles: q.data?.reassignRoles ?? [],
    reasons: q.data?.reasons ?? Object.keys(OWNERSHIP_REASONS),
    error: q.error,
  };
}

/**
 * Reassign an RM's book — an RM head moves every counterparty of an RM who is unavailable or has left to another RM,
 * as one batch the receiving RM accepts at once. Shown only to holders of the reassign role.
 */
function ReassignBook() {
  const { actor, roles } = useApp();
  const policy = useOwnershipPolicy();
  const { counterparties } = useCounterparties({ passive: true });
  const rmDir = useRmDirectory();
  const { run, busy } = useAction();
  if (!roles.some((r) => policy.reassignRoles.includes(r))) return null;
  const books = new Map<string, number>();
  for (const c of counterparties) if (c?.rmId) books.set(String(c.rmId), (books.get(String(c.rmId)) ?? 0) + 1);
  const owners = [...books.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  const receivers = rmDir.rms.filter((r) => !sameActor(r, actor));
  const open = () => run((input) => initiation.reassignBook({
    fromRm: String(input?.fromRm ?? ""), toRm: String(input?.toRm ?? "").trim(), reason: String(input?.reason ?? ""),
    note: (input?.note as string) || undefined,
  }, actor), {
    confirm: {
      title: "Reassign an RM's book", confirmLabel: "Reassign the book", tone: "danger",
      body: "Every counterparty the RM owns moves to the receiving RM as one batch, pending their acceptance. Pending transfers on those counterparties, and transfers waiting on the outgoing RM, are replaced. You cannot name yourself as the receiving RM.",
      fields: [
        { name: "fromRm", label: "RM whose book moves", kind: "select", required: true,
          options: owners.map(([rm, n]) => ({ code: rm, label: `${rm} (${n} counterpart${n === 1 ? "y" : "ies"})` })) },
        receivers.length > 0
          ? { name: "toRm", label: "Receiving RM", kind: "select", required: true, options: receivers.map((r) => ({ code: r, label: r })) }
          : { name: "toRm", label: "Receiving RM (the RM directory could not list RMs)", kind: "text", required: true },
        { name: "reason", label: "Reason", kind: "select", required: true,
          options: policy.reasons.map((r) => ({ code: r, label: OWNERSHIP_REASONS[r] ?? humanize(r) })) },
        { name: "note", label: "Note (optional)", kind: "textarea" },
      ],
    },
    success: (r: any) => `Book reassignment ${r?.batchRef}: ${r?.count} counterpart${r?.count === 1 ? "y" : "ies"} of ${r?.fromRm} pending ${r?.toRm}'s acceptance`,
    reload: reloadCounterparties,
  });
  return <GateButton kind="ghost" busy={busy} allowed={owners.length > 0} reason={owners.length ? null : "No counterparty records an owning RM"}
    onClick={open}>Reassign an RM's book…</GateButton>;
}

/** Ownership transfers awaiting the viewer's decision; a book reassignment is accepted or rejected as one batch. */
function OwnershipInbox() {
  const { actor } = useApp();
  const q = useAsync<PendingTransfer[]>(() => initiation.pendingOwnership(actor), [actor]);
  const { run, busy } = useAction();
  if (q.error) return <DegradedNotice source="Ownership transfers" error={q.error}>transfers awaiting you are not listed</DegradedNotice>;
  const rows = q.data ?? [];
  if (!rows.length) return null;
  const batches = new Map<string, PendingTransfer[]>();
  const singles: PendingTransfer[] = [];
  for (const r of rows) {
    if (r.batchRef && r.mode === "REASSIGN") batches.set(r.batchRef, [...(batches.get(r.batchRef) ?? []), r]);
    else singles.push(r);
  }
  const reload = () => { q.reload(); reloadCounterparties(); };
  const decideOne = (r: PendingTransfer, accept: boolean) => run(() => initiation.decideOwnership(r.id, accept, actor), {
    confirm: accept
      ? { title: `Accept ownership of ${r.legalName ?? r.counterpartyReference}?`, confirmLabel: "Accept",
          body: `${r.toRm} becomes the owning RM, replacing ${r.fromRm || "—"}.` }
      : { title: "Reject this transfer?", tone: "danger", confirmLabel: "Reject", body: "The current owner stays." },
    success: accept ? "Ownership accepted" : "Transfer rejected", reload,
  });
  const decideBatch = (ref: string, list: PendingTransfer[], accept: boolean) => run(() => initiation.decideOwnershipBatch(ref, accept, actor), {
    confirm: accept
      ? { title: `Accept ${list.length} counterpart${list.length === 1 ? "y" : "ies"} from ${list[0].fromRm}?`, confirmLabel: "Accept all",
          body: `You become the owning RM of every counterparty in book reassignment ${ref}, and the one who may withdraw their deals.` }
      : { title: `Reject book reassignment ${ref}?`, tone: "danger", confirmLabel: "Reject all", body: `${list[0].fromRm} stays the owner of all ${list.length}.` },
    success: (r: any) => `${accept ? "Accepted" : "Rejected"} ${r?.count ?? list.length} transfer(s) of ${ref}`, reload,
  });
  const cols: Col<PendingTransfer>[] = [
    { key: "legalName", header: "Counterparty", render: (r) => <span>{r.legalName ?? "—"} <span className="ref muted">{r.counterpartyReference}</span></span>, value: (r) => r.legalName ?? "" },
    { key: "mode", header: "Transfer", render: (r) => <span>{humanize(r.mode)}: {r.fromRm || "—"} → {r.toRm}</span>, value: (r) => r.mode },
    { key: "requestedBy", header: "Requested by", render: (r) => <span>{r.requestedBy ?? "—"} · {fmt.dateTime(r.requestedAt)}</span>, value: (r) => r.requestedBy ?? "" },
    { key: "act", header: "", render: (r) => (
      <span className="btnrow">
        <Button size="sm" busy={busy} onClick={() => decideOne(r, true)}>Accept</Button>
        <Button size="sm" kind="ghost" busy={busy} onClick={() => decideOne(r, false)}>Reject…</Button>
      </span>
    ) },
  ];
  return (
    <Card id="ownership-inbox" title={`Ownership transfers awaiting you (${rows.length})`} sub="The owning RM is the one who may withdraw a counterparty's deals">
      {[...batches.entries()].map(([ref, list]) => (
        <Notice key={ref} kind="gate" lane="human" laneLabel="RECEIVING RM ACCEPTS"
          title={`Book reassignment ${ref}: ${list.length} counterpart${list.length === 1 ? "y" : "ies"} of ${list[0].fromRm || "—"} → ${list[0].toRm}`}>
          Requested by {list[0].requestedBy} · {fmt.dateTime(list[0].requestedAt)}
          {list[0].reason ? ` · ${OWNERSHIP_REASONS[list[0].reason] ?? humanize(list[0].reason)}` : ""}
          {list[0].note ? ` — “${list[0].note}”` : ""}.
          <div className="btnrow mt-8">
            <Button size="sm" busy={busy} onClick={() => decideBatch(ref, list, true)}>Accept all {list.length}</Button>
            <Button size="sm" kind="ghost" busy={busy} onClick={() => decideBatch(ref, list, false)}>Reject all…</Button>
          </div>
        </Notice>
      ))}
      {singles.length > 0 && <DataTable id="ownership-inbox" minimal rows={singles} columns={cols} rowKey={(r) => String(r.id)} />}
    </Card>
  );
}
