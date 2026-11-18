import { type ReactNode, useEffect, useRef, useState } from "react";
import { config, counterparty, documents, fmt, initiation, masters, profileSuggestions, sourceIngest } from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, CodeSelect, DatePicker, DeterministicBadge, EmptyState, EntityPicker, type EntityPickerItem,
  Field, GovFlow, humanize, InfoDot, Modal, MultiFileInput, type MultiFileStatus, QuickCreate, Select, SimChip,
  statusTone, Tabs, Unchanged, useAsync, Workspace,
} from "../ui";
import { useCodes } from "../code-values";
import { differsFromCreator } from "../authz";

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
  const v = fromFields ?? s[key];
  return v === "" || v == null ? undefined : v;
}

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
      <div className="scroll-x">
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
                        <input type="checkbox" style={{ width: "auto" }} checked={!!v} onChange={(e) => set(e.target.checked)} />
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
                  <button className="btn subtle iconbtn" aria-label="Remove row" onClick={() => onRemove(i)}>✕</button>
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr><td colSpan={specs.length + 1} className="muted">None yet — use “{addLabel}”.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      <Button kind="subtle" onClick={onAdd}>{addLabel}</Button>
    </>
  );
}

// A tab label that reflects mandatory/complete state from ProfileCompleteness:
// complete → green ✓, mandatory-but-incomplete → amber ●, else the plain label.
function ProfileTabLabel({ base, t }: { base: string; t?: any }) {
  if (!t) return <>{base}</>;
  if (t.complete) return <>{base} <span style={{ color: "var(--ok)" }} aria-label="complete">✓</span></>;
  if (t.mandatory) return <>{base} <span style={{ color: "var(--warn)" }} aria-label="mandatory, incomplete">●</span></>;
  return <>{base}</>;
}

// The deterministic completeness meter shown atop every extended-profile tab.
function ProfileMeter({ completeness }: { completeness: any }) {
  if (!completeness) return null;
  const pct = Math.max(0, Math.min(100, Math.round(completeness.overallPct ?? 0)));
  const tone = pct >= 100 ? "ok" : pct >= 60 ? "warn" : "bad";
  return (
    <div className="card" style={{ margin: "0 0 12px" }}>
      <div className="flexbetween">
        <div>
          <b style={{ fontSize: 13 }}>Profile completeness</b>
          {completeness.basis && <div className="sub">{completeness.basis}</div>}
        </div>
        <span className="btnrow">
          <DeterministicBadge label="DETERMINISTIC" />
          {completeness.signOffBlocked
            ? <Badge kind="warn">SIGN-OFF BLOCKED</Badge>
            : <Badge kind="ok">SIGN-OFF READY</Badge>}
        </span>
      </div>
      <div className="xai-conf" style={{ marginTop: 8 }}>
        <div className="xai-conf-row">
          <span className="xai-conf-label">Overall</span>
          <span className={`xai-conf-val ${tone}`}>{pct}%</span>
        </div>
        <div className="xai-conf-track"><div className={`xai-conf-fill ${tone}`} style={{ width: `${pct}%` }} /></div>
      </div>
      <div className="prov-chips" style={{ marginTop: 10 }}>
        {(completeness.tabs || []).map((t: any) => {
          const done = !!t.complete;
          const mandIncomplete = !done && !!t.mandatory;
          const col = done ? "var(--ok)" : mandIncomplete ? "var(--warn)" : "var(--muted)";
          return (
            <span key={t.key} className="prov-chip" style={{ borderColor: col, color: col }}
              title={`${t.label}${t.mandatory ? " (mandatory)" : ""} · ${t.filled}/${t.required} filled`}>
              {done ? "✓" : mandIncomplete ? "●" : "○"} {t.label}{t.mandatory ? " *" : ""}{" "}
              <small>{t.filled}/{t.required}</small>
              {(t.missing || []).length > 0 && <InfoDot text={`Missing: ${(t.missing || []).join(", ")}`} />}
            </span>
          );
        })}
      </div>
    </div>
  );
}

/* ============================================================================
   UBO ownership graph — a genuinely visual, DETERMINISTIC rendering of the graph
   the backend computed (uboGraph: nodes + edges). Nodes are laid out in layers by
   ownership depth from the ROOT (BFS along child→parent/owner links; DAG-safe), with
   the ROOT at the bottom and its owners stacked above. Edges carry the layer ownership
   fraction (shown as a %); PERSON nodes show their computed effective ownership; UBO
   (≥10%), CONTROL (≥25%) and REVIEW nodes are highlighted. No AI, no mutation — this
   renders exactly what the deterministic roll-up returned.
   ============================================================================ */
function UboGraphView({ nodes, edges }: { nodes: any[]; edges: any[] }) {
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
          const control = eff >= 0.25;
          const cls = [
            "ubo-gnode",
            `t-${String(n.nodeType || "ENTITY").toLowerCase()}`,
            n.needsReview ? "review" : control ? "control" : n.ubo ? "ubo" : "",
          ].filter(Boolean).join(" ");
          return (
            <div key={n.nodeKey} className={cls} style={{ position: "absolute", left: p.x, top: p.y, width: boxW }}>
              <div className="ubo-gnode-type">{n.nodeType}</div>
              <div className="ubo-gnode-name" title={n.name}>{n.name || n.nodeKey}</div>
              {n.nodeType === "PERSON" && <div className="ubo-gnode-eff">{(eff * 100).toFixed(1)}% effective</div>}
              {(n.ubo || control || n.needsReview) && (
                <div className="ubo-gnode-badges">
                  {n.ubo && <span className="ubo-tag ubo">UBO</span>}
                  {control && <span className="ubo-tag control">CONTROL ≥25%</span>}
                  {n.needsReview && <span className="ubo-tag review">REVIEW</span>}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// Full onboarding form — a CENTERED modal. Risk-flag checkboxes are rendered from the
// config-driven RISK_FLAG catalogue, each with an inline "what it does" hint.
function CreateForm({ onClose, onDone, actor, notify, onboardingJurisdictions }: {
  onClose: () => void;
  onDone: (id: number) => void;
  actor: string;
  notify: (text: string, err?: boolean) => void;
  onboardingJurisdictions: any[];
}) {
  const catalogue = useAsync<any[]>(() => counterparty.riskFlags(), []);
  // The master engine serves records alphabetically by recordKey; re-sort by the catalogue's
  // own `order` so the checkboxes render in the intended sequence (matches ScreeningService).
  const flagDefs = [...(catalogue.data && catalogue.data.length ? catalogue.data : FALLBACK_FLAGS)]
    .sort((a: any, b: any) => (a?.payload?.order ?? 999) - (b?.payload?.order ?? 999));
  // RM directory — sourced from the ACTOR_ROLE master (users granted an RM / RM_HEAD role),
  // degrading gracefully to the seeded RMs when the master is empty/unreachable.
  const rmDirectory = useAsync<any[]>(() => masters.list("ACTOR_ROLE").catch(() => []), []);
  const rmFromMaster = (rmDirectory.data || [])
    .filter((r: any) => {
      const p = r?.payload || {};
      const roles: string[] = Array.isArray(p.roles) ? p.roles.map(String) : (p.role ? [String(p.role)] : []);
      return roles.some((x) => /RM/i.test(x));
    })
    .map((r: any) => String(r.recordKey))
    .filter(Boolean);
  const rmOptions = Array.from(new Set(rmFromMaster.length ? rmFromMaster : ["rm.user", "rm.head"]));
  const [f, setF] = useState<any>({
    legalName: "", legalForm: "PRIVATE_LTD", registrationNo: "", cin: "", gstin: "",
    jurisdiction: "IN-RBI", segment: "MID_CORPORATE", sector: "MANUFACTURING", country: "IN",
    rmId: "", groupTag: "",
  });
  const [flags, setFlags] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [detected, setDetected] = useState<any | null>(null);
  const toggle = (k: string) => setFlags((prev) => ({ ...prev, [k]: !prev[k] }));

  // AI EXTRACTS -> HUMAN CONFIRMS: upload one OR MORE trade licences / MOA / AOA; each is parsed
  // (Promise.allSettled, so one bad file never fails the batch) and the suggestions are MERGED
  // first-non-empty-wins across files. Nothing is committed - the human edits and submits. We only
  // overwrite an identity field the merged parse actually returned, never a value already typed.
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
        legalName: extractField(s, "legalName") ?? prev.legalName,
        registrationNo: extractField(s, "registrationNo") ?? prev.registrationNo,
        cin: extractField(s, "cin") ?? prev.cin,
        gstin: extractField(s, "gstin") ?? prev.gstin,
      }));
      setDetected(s);
      const n = ok.length;
      notify(
        s.contentDerived
          ? `Fields pre-filled from ${n} document${n === 1 ? "" : "s"} - review & edit before onboarding${failed ? ` (${failed} could not be read)` : ""}`
          : `No fields recognised - enter the details manually${failed ? ` (${failed} could not be read)` : ""}`,
        !s.contentDerived,
      );
    } catch (e: any) { notify(e.message, true); } finally { setExtracting(false); }
  };

  const submit = async () => {
    setBusy(true);
    try {
      const body: any = {
        ...f, sector: f.sector, country: f.country,
        listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false,
        highRiskJurisdiction: false, complexOwnership: false, extraRiskFlags: {},
      };
      for (const [key, on] of Object.entries(flags)) {
        if (!on) continue;
        const field = KNOWN_FLAG_FIELD[key];
        if (field) body[field] = true; else body.extraRiskFlags[key] = true;
      }
      const cp = await counterparty.create(body, actor);
      notify(`Onboarded ${cp.legalName} · CDD ${cp.cddTier}`);
      onDone(cp.id);
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };

  return (
    <Modal
      title="New counterparty" wide onClose={onClose}
      sub="Onboard an obligor — segment, jurisdiction, sector/country and the risk flags that drive CDD intensity + screening."
      footer={<><Button kind="subtle" onClick={onClose}>Cancel</Button>
        <Button onClick={submit} busy={busy} disabled={!f.legalName || !f.rmId}>Onboard</Button></>}
    >
      {/* PARSER EXTRACTS → HUMAN CONFIRMS: optional doc upload that pre-fills the identity fields.
          Advisory only — nothing is committed until the human reviews and clicks Onboard.
          ATTRIBUTION: the backend is counterparty-service's DocFieldExtractionService, which has no
          LlmClient and stamps audit.engine — text comes out of PDFBox (or a UTF-8 decode) and every
          field is a deterministic label/regex match. This card used to claim "AI EXTRACTS" three
          lines above body copy that correctly called it "the deterministic parser", contradicting
          itself on screen. The deterministic copy was the true half, so the lane follows it. */}
      <div className="card" style={{ margin: "0 0 12px", background: "var(--det-soft)", borderStyle: "dashed" }}>
        <div className="flexbetween" style={{ alignItems: "flex-start" }}>
          <div>
            <div className="flexbetween" style={{ gap: 8, justifyContent: "flex-start" }}>
              <b style={{ fontSize: 13 }}>Autofill from a document</b>
              <GovFlow lane="deterministic" ai="PARSER EXTRACTS" human="HUMAN CONFIRMS" note="trade licence · MOA · AOA — advisory, editable, never auto-committed" />
            </div>
            <div className="sub" style={{ marginTop: 4 }}>
              Upload one or more trade licences / MOA / AOA (PDF or text). The deterministic parser
              suggests the legal name, CIN, registration no and GSTIN from each document's own text,
              merged first-non-empty-wins - you still review, edit and submit.
            </div>
          </div>
          <MultiFileInput
            accept=".pdf,.txt,.csv,.md,application/pdf,text/plain"
            disabled={extracting}
            buttonLabel={extracting ? "Extracting..." : "Choose documents"}
            ariaLabel="Autofill documents"
            onChange={(files) => { if (files.length) handleExtractMulti(files); }}
          />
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
            if (v != null && v !== "") chips.push({ k, label, v: String(v) });
          };
          push("pan", "PAN"); push("lei", "LEI"); push("tan", "TAN");
          push("incorporationDate", "incorporated");
          push("registeredAddress", "address");
          push("ownershipType", "ownership"); push("listingStatus", "listing");
          push("website", "website"); push("email", "email"); push("phone", "phone");
          push("natureOfBusiness", "business");
          const auditor = extractField(detected, "statutoryAuditorName") ?? extractField(detected, "statutoryAuditor");
          if (auditor) chips.push({ k: "auditor", label: "auditor", v: String(auditor) });
          if (dirs.length) chips.push({ k: "directors", label: "directors", v: dirs.map((d) => d.name).join(", ") });
          if (chips.length === 0) return null;
          return (
            <div className="prov-chips" style={{ marginTop: 8 }}>
              {/* Same deterministic parser as the card above (DocFieldExtractionService, no
                  LlmClient, audit.engine) - these are the fields it recognised but has no
                  onboarding input for. Advisory, not stored; never a model output. */}
              <DeterministicBadge label="ALSO DETECTED · advisory (not stored)" />
              {chips.map((c) => (
                <span key={c.k} className="prov-chip" title={c.v}>{c.label} · {c.v.length > 40 ? c.v.slice(0, 40) + "…" : c.v}</span>
              ))}
              <span className="sub" style={{ width: "100%", marginTop: 2 }}>
                Profile fields are pre-fillable from the borrower profile's own autofill after onboarding — human confirms, nothing auto-committed.
              </span>
            </div>
          );
        })()}
      </div>
      <Field label="Legal name" required>
        <input value={f.legalName} onChange={(e) => setF({ ...f, legalName: e.target.value })} placeholder="e.g. Meridian Steel Ltd" />
      </Field>
      <div className="grid cols-2">
        <Field label="Registration / trade-licence no" hint="CIN or trade-licence number">
          <input value={f.registrationNo} onChange={(e) => setF({ ...f, registrationNo: e.target.value })} placeholder="e.g. U27100MH2015PLC123456" />
        </Field>
        <Field label="CIN" hint="India Corporate Identification Number">
          <input value={f.cin} onChange={(e) => setF({ ...f, cin: e.target.value })} placeholder="21-char CIN" />
        </Field>
        <Field label="GSTIN" hint="India GST identification number">
          <input value={f.gstin} onChange={(e) => setF({ ...f, gstin: e.target.value })} placeholder="15-char GSTIN" />
        </Field>
        <Field label="Legal form" hint="Constitution — drives KYB documentation">
          <CodeSelect domain="LEGAL_FORM" value={f.legalForm} onChange={(v) => setF({ ...f, legalForm: v })} />
        </Field>
        <Field label="Jurisdiction" hint="Onboarding is RBI (India) only.">
          <Select value={f.jurisdiction} onChange={(v) => setF({ ...f, jurisdiction: v })}
            options={onboardingJurisdictions.map((j: any) => ({ code: j.code, label: j.code }))} />
        </Field>
        <Field label="Segment">
          <CodeSelect domain="SEGMENT" value={f.segment} onChange={(v) => setF({ ...f, segment: v })} />
        </Field>
        <Field label="Sector">
          <CodeSelect domain="SECTOR" value={f.sector} onChange={(v) => setF({ ...f, sector: v })} />
        </Field>
        <Field label="Country">
          <CodeSelect domain="COUNTRY" value={f.country} onChange={(v) => setF({ ...f, country: v })} />
        </Field>
        <Field label="Relationship Manager (RM)" required
          hint="Owning RM — drives coverage & segregation-of-duties. Defaults server-side to the creator if unset.">
          <Select value={f.rmId} onChange={(v) => setF({ ...f, rmId: v })} placeholder="— select RM —"
            options={rmOptions} />
        </Field>
        <Field label="Group (optional)" hint="Borrower-group tag for combined exposure / group decisioning">
          <input value={f.groupTag} onChange={(e) => setF({ ...f, groupTag: e.target.value })} placeholder="e.g. MERIDIAN_GROUP" />
        </Field>
      </div>
      <div className="sub" style={{ marginTop: 6 }}>
        Risk flags <InfoDot text="Each flag's advisory screening (severity/score/list) is configurable in the RISK_FLAG master; CDD-tier triggers are authored in the jurisdiction's CDD_TIERS pack. Flags never move an authoritative rating, pricing or CDD figure of record." />
      </div>
      <div className="grid cols-2" style={{ gap: 6 }}>
        {flagDefs.map((r: any) => (
          <label key={r.recordKey} className="inline" style={{ fontSize: 13 }}
            title={flagImpact(r.payload)}>
            <input type="checkbox" style={{ width: "auto" }}
              checked={!!flags[r.recordKey]} onChange={() => toggle(r.recordKey)} />{" "}
            {r.payload?.label || humanize(r.recordKey)}
            {r.payload?.cddImpact === "ENHANCED" && <> <Badge kind="warn">ENHANCED</Badge></>}
            {r.payload?.cddImpact === "SIMPLIFIED" && <> <Badge kind="info">SIMPLIFIED</Badge></>}
          </label>
        ))}
      </div>
    </Modal>
  );
}

// CRM as system-of-record: pull a borrower and create it as a GOVERNED PROSPECT (centered modal).
function PullBorrowerForm({ onClose, onDone, actor, notify }: {
  onClose: () => void;
  onDone: (id?: number) => void;
  actor: string;
  notify: (text: string, err?: boolean) => void;
}) {
  const [crmId, setCrmId] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const submit = async () => {
    setBusy(true);
    try {
      const r = await initiation.pullBorrower(crmId.trim() ? { crmId: crmId.trim() } : {}, actor);
      setResult(r);
      notify(
        r.created ? `Governed prospect created: ${r.counterpartyRef}`
          : r.matchedExisting ? "Idempotent re-pull — counterparty already created from this CRM id"
          : `Linked to existing counterparty (${r.dedupMatches} dedup match${r.dedupMatches === 1 ? "" : "es"})`,
      );
      onDone(r.counterpartyId);
    } catch (e: any) { notify(e.message, true); }
    finally { setBusy(false); }
  };
  return (
    <Modal
      title="Pull borrower from CRM" onClose={onClose}
      sub="CRM is the system-of-record for obligor creation. A pull always yields a governed PROSPECT — a named human then promotes it to an obligor."
      footer={<><Button kind="subtle" onClick={onClose}>Close</Button>
        <Button onClick={submit} busy={busy}>Pull from CRM</Button></>}
    >
      <GovFlow lane="deterministic" ai="CRM PULL" human="HUMAN PROMOTES → OBLIGOR"
        note="dedup · negative-check · idempotency · audit all fire" />
      <div className="spacer" />
      <Field label="CRM borrower id" hint="Leave blank to pull the default sample borrower.">
        <input value={crmId} onChange={(e) => setCrmId(e.target.value)} placeholder="e.g. CRM-1001" />
      </Field>
      <div style={{ marginTop: 4 }}><SimChip title="The CRM source is simulated by default (no external system). Set helix.crm.fetch.base-url at deployment for a live pull." /> CRM fetch is a dummy integration until a live CRM base-url is configured.</div>
      {result && (
        <div className="grid" style={{ marginTop: 12, gap: 8 }}>
          <div className="btnrow" style={{ flexWrap: "wrap" }}>
            <Badge kind="warn">PROSPECT</Badge>
            <Badge kind={statusTone(result.lifecycleStatus)}>{result.lifecycleStatus}</Badge>
            {result.created && <Badge kind="ok">CREATED</Badge>}
            {result.matchedExisting && <Badge kind="info">IDEMPOTENT RE-PULL</Badge>}
            {!result.created && !result.matchedExisting && result.dedupMatches > 0 && <Badge kind="info">DEDUP-LINKED</Badge>}
            {result.negativeHit && <Badge kind="bad">NEGATIVE-LIST HIT</Badge>}
          </div>
          <div className="kv">
            <div className="k">Reference</div><div className="v">{result.counterpartyRef}</div>
            <div className="k">CRM id</div><div className="v">{result.crmId || "—"}</div>
            <div className="k">Record type</div><div className="v">{result.recordType}</div>
            <div className="k">Dedup matches</div><div className="v">{result.dedupMatches}</div>
          </div>
          <div className="gate">{result.message}</div>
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
function AutoFetch({ id, actor, notify }: { id: number; actor: string; notify: (text: string, err?: boolean) => void }) {
  const bureau = useAsync<any>(() => sourceIngest.latestBureau(id).catch(() => null), [id]);
  const crm = useAsync<any>(() => sourceIngest.latestCrm(id).catch(() => null), [id]);
  const [busyB, setBusyB] = useState(false);
  const [busyC, setBusyC] = useState(false);

  const pullBureau = async () => {
    setBusyB(true);
    try { const r = await sourceIngest.pullBureau(id, actor); notify(r.duplicate ? "Idempotent replay — bureau report already ingested" : "Bureau report pulled (advisory input)"); bureau.reload(); }
    catch (e: any) { notify(e.message, true); } finally { setBusyB(false); }
  };
  const pullCrm = async () => {
    setBusyC(true);
    try { const r = await sourceIngest.pullCrm(id, actor); notify(r.duplicate ? "Idempotent replay — CRM profile already ingested" : "CRM profile pulled (advisory input)"); crm.reload(); }
    catch (e: any) { notify(e.message, true); } finally { setBusyC(false); }
  };

  const b = bureau.data;
  const p = crm.data;
  return (
    <Card title="Auto data fetch"
      sub="Pull credit-bureau + CRM data from source systems."
      right={<span className="btnrow"><SimChip title="Bureau + CRM pulls are simulated stand-ins by default (no external system). Live connectors wire in at deployment." /><DeterministicBadge label="ADVISORY INPUT" /></span>}>
      <div className="prov-chips" style={{ marginBottom: 4 }}>
        <span className="prov-chip">Advisory input <InfoDot text="Fetched data is an advisory INPUT carrying provenance. A pull never moves the authoritative rating, pricing or CDD figure of record." /></span>
        <Unchanged label="FIGURES OF RECORD · UNCHANGED" />
      </div>

      <div className="grid cols-2" style={{ marginTop: 10 }}>
        {/* ---- credit bureau ---- */}
        <div className="card" style={{ margin: 0 }}>
          <div className="flexbetween">
            <div><h3 style={{ margin: 0 }}>Credit bureau <SimChip /></h3><div className="sub">Score · tradelines · delinquencies</div></div>
            <Button kind="subtle" busy={busyB} onClick={pullBureau}>Pull bureau report</Button>
          </div>
          {bureau.loading ? <div className="loading" /> : b ? (
            <>
              <ProvChips rec={b} />
              <div className="kv" style={{ marginTop: 8 }}>
                <div className="k">Bureau score</div>
                <div className="v">{b.creditScore ?? "—"} {b.scoreModel && <small className="prov">{b.scoreModel}</small>}</div>
                <div className="k">Inquiries (6m)</div><div className="v">{b.inquiriesLast6m}</div>
                <div className="k">Delinquencies (24m)</div><div className="v">{b.delinquenciesLast24m}</div>
                <div className="k">Open tradelines</div><div className="v">{b.openTradelines}</div>
                <div className="k">Total outstanding</div><div className="v">{fmt.money(b.totalOutstanding)}</div>
                {b.oldestAccountMonths != null && (<><div className="k">Oldest account</div><div className="v">{b.oldestAccountMonths} mo</div></>)}
              </div>
            </>
          ) : (
            <EmptyState glyph="↧" title="No bureau report yet" sub="Pull a report to populate this panel." />
          )}
        </div>

        {/* ---- CRM ---- */}
        <div className="card" style={{ margin: 0 }}>
          <div className="flexbetween">
            <div><h3 style={{ margin: 0 }}>CRM profile <SimChip /></h3><div className="sub">Relationship · products · segment</div></div>
            <Button kind="subtle" busy={busyC} onClick={pullCrm}>Pull CRM profile</Button>
          </div>
          {crm.loading ? <div className="loading" /> : p ? (
            <>
              <ProvChips rec={p} />
              <div className="kv" style={{ marginTop: 8 }}>
                <div className="k">CRM id</div><div className="v">{p.crmId || "—"}</div>
                <div className="k">Account</div><div className="v">{p.accountName || "—"}</div>
                <div className="k">Relationship mgr</div><div className="v">{p.relationshipManager || "—"}</div>
                <div className="k">Segment</div><div className="v">{p.segment || "—"}</div>
                <div className="k">Relationship value</div><div className="v">{fmt.money(p.relationshipValue)}</div>
                <div className="k">Lifecycle stage</div><div className="v">{p.lifecycleStage || "—"}</div>
                {(p.productsHeld || []).length > 0 && (<><div className="k">Products</div><div className="v">{p.productsHeld.join(", ")}</div></>)}
              </div>
            </>
          ) : (
            <EmptyState glyph="↧" title="No CRM profile yet" sub="Pull a profile to populate this panel." />
          )}
        </div>
      </div>
    </Card>
  );
}

// Prospect-stage actions — the missing promotion step. A prospect can be promoted to an obligor
// (initiation.approve) by a named human who differs from the creator (SoD, enforced server-side).
function ProspectActions({ id, c, act, actor }: {
  id: number;
  c: any;
  act: (fn: () => Promise<any>, ok: string) => Promise<void>;
  actor: string;
}) {
  const summary = useAsync<any>(() => initiation.summary(id).catch(() => null), [id]);
  const s = summary.data;
  const blockers: string[] = (s?.blockers || []) as string[];
  return (
    <div style={{ marginTop: 8 }}>
      <div className="gate">
        This is a governed PROSPECT (a draft lead), not yet an obligor. Creating it added the lead;
        a named human now <strong>promotes it to an obligor</strong>. The promoter must differ from
        the creator ({c.createdBy || c.rmId || "—"}) — segregation of duties.
      </div>
      {blockers.length > 0 && (
        <div className="prov-chips" style={{ marginTop: 8 }}>
          {blockers.map((b, i) => <span key={i} className="prov-chip" style={{ borderColor: "var(--warn)", color: "var(--warn)" }}>⚠ {b}</span>)}
        </div>
      )}
      <div className="btnrow" style={{ marginTop: 10 }}>
        <span className="authz-gate"
          title={differsFromCreator(actor, c.createdBy) ? undefined
            : "Requires a different approver than the creator — segregation of duties"}>
          <Button disabled={!differsFromCreator(actor, c.createdBy)}
            onClick={() => act(() => initiation.approve(id, actor), "Prospect promoted to obligor")}>Promote to obligor</Button>
        </span>
        <Button kind="ghost" onClick={() => {
          const reason = window.prompt("Drop this prospect — reason?");
          if (reason) act(() => initiation.decide(id, { proceed: false, reason }, actor), "Prospect dropped");
        }}>Drop prospect</Button>
      </div>
    </div>
  );
}

// A single screening-hit rationale cell — shows AI/vendor/human provenance, and when no model
// drafted a rationale (governed: no simulated text) offers a named-human to enter one.
function RationaleCell({ hit, onSaved, actor, notify }: {
  hit: any;
  onSaved: () => void;
  actor: string;
  notify: (text: string, err?: boolean) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const src = hit.rationaleSource || (hit.aiRationale ? "AI" : "NONE");
  const body = src === "HUMAN" ? hit.humanRationale : hit.aiRationale;

  if (src === "AI") return <span title={body}><Badge kind="ai">AI</Badge> <small className="prov">drafted</small></span>;
  if (src === "EXTERNAL") return <span title={body}><Badge kind="info">VENDOR</Badge> <small className="prov">provenance</small></span>;
  if (src === "HUMAN") return <span title={body}><Badge kind="ok">HUMAN</Badge> <small className="prov">{(body || "").slice(0, 24)}{(body || "").length > 24 ? "…" : ""}</small></span>;

  // NONE — no model configured; a named human enters the rationale (no fabricated text).
  if (!editing) {
    return <button className="btn subtle" style={{ fontSize: 11, padding: "4px 8px" }} onClick={() => setEditing(true)}>＋ add rationale</button>;
  }
  return (
    <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
      <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Named-human rationale" style={{ fontSize: 12, width: 160 }} />
      <button className="btn subtle" style={{ fontSize: 11, padding: "4px 8px" }} disabled={busy || !text.trim()}
        onClick={async () => {
          setBusy(true);
          try { await counterparty.setRationale(hit.id, text.trim(), actor); notify("Rationale recorded"); onSaved(); }
          catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
        }}>Save</button>
    </div>
  );
}

// Advisory "Suggested from documents (AI)" panel — lists PENDING borrower-profile prefill
// suggestions routed from confirmed doc-intel extractions (KYC / constitution / UBO / bank /
// bureau / tax). A named human Applies (the audited human gate + profile write) or Dismisses each.
// Zero suggestions render nothing (quiet empty state). Governance: AI SUGGESTS -> HUMAN APPLIES;
// no authoritative figure is touched — this only prefills descriptive profile fields.
function ProfileSuggestions({ reference, onApply, actor, notify }: {
  reference: string;
  onApply: (s: any) => Promise<void>;
  actor: string;
  notify: (text: string, err?: boolean) => void;
}) {
  const sugg = useAsync<any[]>(() => profileSuggestions.list(reference), [reference]);
  const [busyId, setBusyId] = useState<number | null>(null);
  const items = sugg.data || [];
  if (!sugg.loading && items.length === 0) return null;
  const cellValue = (cell: any) =>
    cell && typeof cell === "object" && !Array.isArray(cell) && "value" in cell ? cell.value : cell;
  const cellConf = (cell: any) =>
    cell && typeof cell === "object" && !Array.isArray(cell) && cell.confidence != null ? Number(cell.confidence) : null;
  const apply = async (s: any) => {
    setBusyId(s.id);
    try { await onApply(s); sugg.reload(); }
    catch (e: any) { notify(e.message, true); } finally { setBusyId(null); }
  };
  const dismiss = async (s: any) => {
    setBusyId(s.id);
    try { await profileSuggestions.dismiss(s.id, actor); notify("Suggestion dismissed"); sugg.reload(); }
    catch (e: any) { notify(e.message, true); } finally { setBusyId(null); }
  };
  // ATTRIBUTION: these rows are produced by counterparty-service's ProfileSuggestionService,
  // which injects NO LlmClient and stamps audit.engine (actorType SYSTEM, actor "engine") - it
  // cannot call a model under ANY configuration; the fields arrive already extracted and are only
  // re-keyed onto borrower-profile field names. So the AI claim here was not merely half-right on
  // the shipped default, it was false outright, and it is removed rather than made conditional.
  // The HUMAN APPLIES half is untouched: that gate is real (audit.human on apply/dismiss).
  return (
    <Card title="Suggested from documents"
      sub="Advisory borrower-profile prefills from confirmed document extractions - a named human applies each."
      right={<DeterministicBadge label="DETERMINISTIC - ADVISORY" />}>
      <GovFlow lane="deterministic" ai="PARSER SUGGESTS" human="HUMAN APPLIES"
        note="KYC / constitution / UBO / bank / bureau / tax docs - deterministic re-key, advisory, human-gated" />
      {sugg.loading && <div className="loading" />}
      <div className="grid" style={{ gap: 8, marginTop: 8 }}>
        {items.map((s: any) => {
          const cells = Object.entries(s.fields || {});
          return (
            <div key={s.id} className="card" style={{ margin: 0 }}>
              <div className="flexbetween" style={{ alignItems: "flex-start" }}>
                <div className="sub">
                  Source: {humanize(s.sourceType) || "Document"}{s.sourceRef ? ` - ${s.sourceRef}` : ""}{" "}
                  <small className="prov">{fmt.dateTime(s.createdAt)}</small>
                </div>
                <span className="btnrow">
                  <Button busy={busyId === s.id} onClick={() => apply(s)}>Apply</Button>
                  <Button kind="subtle" busy={busyId === s.id} onClick={() => dismiss(s)}>Dismiss</Button>
                </span>
              </div>
              <div className="prov-chips" style={{ marginTop: 6 }}>
                {cells.length === 0
                  ? <span className="muted">No fields.</span>
                  : cells.map(([k, cell]) => {
                      const v = String(cellValue(cell) ?? "");
                      const conf = cellConf(cell);
                      return (
                        <span key={k} className="prov-chip" title={v}>
                          {k}: {v.length > 40 ? v.slice(0, 40) + "..." : v}
                          {conf != null && <small className="prov"> {Math.round(conf * 100)}%</small>}
                        </span>
                      );
                    })}
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

// Post-record document store for the selected counterparty. Upload MULTIPLE files at once, each
// stored via the DMS multipart endpoint (subjectType COUNTERPARTY + subjectRef), looped with
// Promise.allSettled so one bad file cannot fail the batch — per-file status is surfaced. The
// stored StoredDocument rows are listed below (name / type / size / date / uploader).
function DocumentsSection({ reference, actor, notify }: {
  reference: string;
  actor: string;
  notify: (text: string, err?: boolean) => void;
}) {
  const docsAsync = useAsync<any[]>(() => documents.listForSubject("COUNTERPARTY", reference), [reference]);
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
    notify(`${ok} document${ok === 1 ? "" : "s"} stored${failed ? `, ${failed} failed` : ""}`, ok === 0);
    docsAsync.reload();
  };

  const sizeLabel = (n: number) =>
    n == null ? "-"
      : n < 1024 ? `${n} B`
      : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB`
      : `${(n / (1024 * 1024)).toFixed(1)} MB`;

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
      <div className="btnrow" style={{ marginTop: 8 }}>
        <Button onClick={upload} busy={busy} disabled={files.length === 0}>
          Upload{files.length ? ` ${files.length}` : ""}
        </Button>
      </div>
      <div style={{ marginTop: 12 }}>
        {docsAsync.loading ? <div className="loading" /> : rows.length === 0 ? (
          <div className="muted">No documents stored yet.</div>
        ) : (
          <div className="scroll-x">
            <table>
              <thead><tr><th>Name</th><th>Type</th><th className="num">Size</th><th>Stored</th><th>By</th></tr></thead>
              <tbody>
                {rows.map((d: any) => (
                  <tr key={d.id}>
                    <td>{d.filename}</td>
                    <td><small className="prov">{d.contentType || "-"}</small></td>
                    <td className="num">{sizeLabel(d.sizeBytes)}</td>
                    <td>{fmt.dateTime(d.createdAt)}</td>
                    <td>{d.uploadedBy || "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  );
}

function Detail({ id, onChange, actor, notify }: {
  id: number;
  onChange: () => void;
  actor: string;
  notify: (text: string, err?: boolean) => void;
}) {
  const cp = useAsync(() => counterparty.get(id), [id]);
  const hits = useAsync(() => counterparty.screening(id), [id]);
  // Combined UBO read model (nodes AND edges) so the deterministic ownership tree renders on load.
  const graph = useAsync<{ nodes: any[]; edges: any[] }>(
    () => counterparty.uboGraph(id).catch(() => ({ nodes: [], edges: [] })), [id]);
  const profileAsync = useAsync<any>(() => counterparty.profile(id), [id]);
  const [uboNodes, setUboNodes] = useState<UboNode[]>(SAMPLE_UBO_NODES);
  const [uboEdges, setUboEdges] = useState<UboEdge[]>(SAMPLE_UBO_EDGES);
  // Guided "Add owner" input state (friendlier than the raw tables). Ownership entered as a whole
  // percent (0–100) and converted to the 0..1 fraction the API stores.
  const [owner, setOwner] = useState<{ name: string; type: "PERSON" | "ENTITY"; country: string; child: string; pct: string }>(
    { name: "", type: "PERSON", country: "IN", child: "", pct: "" });
  const [tab, setTab] = useState("profile");
  // Inner sub-nav within the "Borrower profile" top tab (the 7 config-governed sections).
  const [profileTab, setProfileTab] = useState("constitution");
  // Editable local copy of BorrowerProfileData, seeded from the loaded view and
  // re-seeded on every reload (so a save picks up server-side normalisation).
  const [pform, setPform] = useState<any>(null);
  const [savingProfile, setSavingProfile] = useState(false);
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
    isMand(tabKey, key) ? <span className="req" style={{ color: "var(--bad)" }} aria-hidden="true"> *</span> : null;

  const act = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); notify(ok); cp.reload(); hits.reload(); graph.reload(); onChange(); }
    catch (e: any) { notify(e.message, true); }
  };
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
    if (cleanNodes.length === 0) { notify("Declare at least one party", true); return; }
    const incomplete = cleanNodes.find((n) => !n.key || !n.name.trim());
    if (incomplete) { notify("Each party needs both a key and a name", true); return; }
    const keys = cleanNodes.map((n) => n.key);
    if (new Set(keys).size !== keys.length) { notify("Party keys must be unique", true); return; }
    const cleanEdges = uboEdges.filter((e) => e.parent || e.child);
    const dangling = cleanEdges.find((e) => !keys.includes(e.parent) || !keys.includes(e.child));
    if (dangling) { notify("Every ownership link must connect two declared parties", true); return; }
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
    if (!name) { notify("Owner name is required", true); return; }
    if (!owner.child) { notify("Select the party this owner holds a stake in", true); return; }
    const pctNum = Number(owner.pct);
    if (!owner.pct || Number.isNaN(pctNum) || pctNum <= 0 || pctNum > 100) {
      notify("Ownership % must be a number between 0 and 100", true); return;
    }
    let key = uboNodes.find((n) => n.name.trim().toLowerCase() === name.toLowerCase() && n.key.trim())?.key;
    if (!key) {
      key = uniqueKey(name, uboNodes.map((n) => n.key));
      setUboNodes((ns) => [...ns, { key: key as string, name, type: owner.type, country: owner.country || "IN", confidence: 0.9 }]);
    }
    setUboEdges((es) => [...es, { parent: key as string, child: owner.child, ownershipPct: pctNum / 100 }]);
    setOwner({ name: "", type: "PERSON", country: cp.data?.country || "IN", child: "", pct: "" });
    notify("Owner added — click “Resolve UBO graph” to recompute effective ownership");
  };
  const ingestFeed = async () => {
    const c = cp.data;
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
    try {
      const r = await counterparty.ingestScreening(id, envelope, actor);
      notify(r.duplicate ? "Idempotent replay — feed already ingested" : `Vendor feed ingested: ${r.message}`);
      hits.reload();
    } catch (e: any) { notify(e.message, true); }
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
    <label className="inline" style={{ fontSize: 13 }}>
      <input type="checkbox" style={{ width: "auto" }} checked={!!pform?.[key]} onChange={(e) => setP(key, e.target.checked)} /> {label}
    </label>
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
        "incorporationDate", "commencementDate", "registrationAuthority", "placeOfIncorporation",
        "ownershipType", "listingStatus", "employeeCount",
        "website", "email", "phone",
        "natureOfBusiness", "industryCode",
        "auditorFirm",
      ]) {
        fillIfEmpty(k, extractField(s, k));
      }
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
    notify("Suggestion applied - profile updated");
    profileAsync.reload();
    onChange();
  };

  const saveProfile = async () => {
    if (!pform) return;
    setSavingProfile(true);
    try {
      const v = await counterparty.saveProfile(id, pform, actor);
      if (v?.profile) setPform(v.profile);
      notify("Borrower profile saved");
      profileAsync.reload();
      onChange();
    } catch (e: any) { notify(e.message, true); }
    finally { setSavingProfile(false); }
  };

  const c = cp.data;
  if (!c) return <Card title="Loading…"><div className="loading" /></Card>;

  // Completeness-driven sign-off gate (deterministic; combined with the SoD gate below).
  const sod = differsFromCreator(actor, c.createdBy);
  const signOffBlocked = !!completeness?.signOffBlocked;
  const labelForTab = (k: string) => {
    const t = (completeness?.tabs || []).find((x: any) => x.key === k || x.label === k);
    return t?.label || humanize(k);
  };
  const blockingLabels: string[] = (completeness?.blockingTabs || []).map(labelForTab);
  const compByKey: Record<string, any> = {};
  for (const t of (completeness?.tabs || [])) compByKey[t.key] = t;
  const currentProfileTabLabel = PROFILE_TAB_DEFS.find((d) => d.key === profileTab)?.label ?? "profile";
  // A single amber dot on the "Borrower profile" top tab when any mandatory section is incomplete.
  const anyProfileMandatoryOpen = (completeness?.tabs || []).some((t: any) => t.mandatory && !t.complete);

  const prospect = isProspect(c);
  const graphNodes: any[] = graph.data?.nodes || [];
  const graphEdges: any[] = graph.data?.edges || [];
  // Existing declared parties (keys) available as ownership targets in the guided add-owner form.
  const ownerTargets = uboNodes.filter((n) => n.key.trim()).map((n) => ({ code: n.key, label: n.name ? `${n.name} (${n.key})` : n.key }));

  return (
    <div className="grid">
      <Card title={c.legalName} sub={`${c.reference} · ${c.jurisdiction} · ${c.segment}`}
        right={<span className="btnrow">
          {prospect && <Badge kind="warn">PROSPECT</Badge>}
          <Badge kind={statusTone(c.kycStatus)}>{c.kycStatus}</Badge>
        </span>}>
        <Tabs
          active={tab} onChange={setTab}
          tabs={[
            { key: "profile", label: "Profile & CDD" },
            {
              key: "borrower",
              label: <>Borrower profile{anyProfileMandatoryOpen && <span style={{ color: "var(--warn)" }} aria-label="mandatory sections incomplete"> ●</span>}</>,
            },
            { key: "screening", label: `Screening${(hits.data || []).length ? ` · ${hits.data!.length}` : ""}` },
            { key: "ubo", label: "UBO graph" },
            { key: "fetch", label: "Data fetch" },
          ]}
        />

        {tab === "profile" && (
          <div role="tabpanel" id="tabpanel-profile" aria-labelledby="tab-profile">
            <div className="kv">
              <div className="k">Record type</div>
              <div className="v">{prospect ? "Prospect (draft lead)" : "Obligor"} · {humanize(c.lifecycleStatus)}</div>
              <div className="k">CDD tier</div>
              <div className="v">{c.cddTier} <InfoDot text="CDD tier is derived deterministically from the jurisdiction's CDD_TIERS rule pack (ENHANCED/SIMPLIFIED triggers, configurable via maker-checker). Deterministic; never moves an authoritative figure." /></div>
              <div className="k">Re-KYC due</div><div className="v">{fmt.date(c.reKycDueDate)}</div>
              <div className="k">Sector</div><div className="v">{humanize(c.sector) || "—"}</div>
              <div className="k">Country</div><div className="v">{c.country || "—"}</div>
              <div className="k">Created by</div><div className="v">{c.createdBy || c.rmId || "—"}</div>
              <div className="k">Verified by</div><div className="v">{c.verifiedBy || "—"}</div>
            </div>

            {prospect ? (
              <ProspectActions id={id} c={c} act={act} actor={actor} />
            ) : (
              <>
                <div className="prov-chips" style={{ marginTop: 8 }}>
                  <span className="prov-chip">HITL sign-off <InfoDot text="Final CDD risk-tier sign-off is a named-human action: it requires a different human than the creator (segregation of duties) and blocks while any screening hit ≥ MEDIUM is open." /></span>
                </div>
                <div className="btnrow" style={{ marginTop: 8 }}>
                  <Button onClick={() => { setTab("screening"); act(() => counterparty.runScreening(id, actor), "Screening run"); }}>Run screening</Button>
                  <span className="authz-gate"
                    title={!sod ? "Requires a different signer than the creator — segregation of duties"
                      : signOffBlocked ? `Complete mandatory profile tabs before sign-off: ${blockingLabels.join(", ")}`
                      : undefined}>
                    <Button kind="ghost" disabled={c.kycStatus === "VERIFIED" || !sod || signOffBlocked}
                      onClick={() => act(() => counterparty.verifyKyc(id, actor), "KYC verified — CDD tier signed off")}>Sign off CDD / Verify KYC</Button>
                  </span>
                  <Button kind="danger" disabled={c.lifecycleStatus === "CLOSED"}
                    onClick={() => {
                      const reason = window.prompt("Close relationship — reason?");
                      if (reason) act(() => counterparty.close(id, { reason }, actor), "Relationship closed");
                    }}>{c.lifecycleStatus === "CLOSED" ? "Closed" : "Close relationship"}</Button>
                </div>
                {signOffBlocked && blockingLabels.length > 0 && (
                  <div className="gate" style={{ marginTop: 8 }}>
                    Complete mandatory tabs ({blockingLabels.join(", ")}) before sign-off.
                  </div>
                )}
              </>
            )}
          </div>
        )}

        {tab === "screening" && (
          <div role="tabpanel" id="tabpanel-screening" aria-labelledby="tab-screening">
            <div className="flexbetween" style={{ marginBottom: 8 }}>
              <div className="sub">Disposition is a named-human action (no auto-clear ≥ SEVERE). <SimChip title="Run screening self-generates advisory hits from the counterparty's flags — a demo stand-in for a real screening vendor. Ingest a vendor feed for the authoritative path." /> self-screening</div>
              <div className="btnrow">
                <Button kind="subtle" onClick={() => act(() => counterparty.runScreening(id, actor), "Screening run")}>Run screening</Button>
                <Button kind="subtle" onClick={ingestFeed}>Ingest vendor feed <SimChip label="DEMO" title="Injects a canned WorldCheck sample via the canonical ingest contract; no external call." /></Button>
              </div>
            </div>
            {(hits.data || []).length === 0 ? <div className="muted">No hits — run screening.</div> : (
              <table>
                <thead><tr><th>Source</th><th className="num">Score</th><th>Severity</th><th>Rationale</th><th>Disposition</th></tr></thead>
                <tbody>
                  {hits.data!.map((h: any) => (
                    <tr key={h.id}>
                      <td>{h.listSource}<br /><small className="prov">{(h.matchedAttributes || []).join(", ")}</small></td>
                      <td className="num">{h.matchScore.toFixed(2)}</td>
                      <td><Badge kind={h.severity === "SEVERE" ? "bad" : h.severity === "HIGH" ? "warn" : "info"}>{h.severity}</Badge></td>
                      <td><RationaleCell hit={h} onSaved={() => hits.reload()} actor={actor} notify={notify} /></td>
                      <td>
                        {h.disposition === "OPEN" ? (
                          <div className="btnrow">
                            <button className="btn subtle" style={{ fontSize: 11, padding: "4px 8px" }}
                              onClick={() => act(() => counterparty.disposition(h.id, { disposition: "FALSE_POSITIVE", note: "reviewed" }, actor), "Dispositioned")}>False+</button>
                            <button className="btn danger" style={{ fontSize: 11, padding: "4px 8px" }}
                              onClick={() => {
                                if (window.confirm("Escalate this hit to the MLRO? The disposition cannot be reopened."))
                                  act(() => counterparty.disposition(h.id, { disposition: "ESCALATED", note: "to MLRO" }, actor), "Escalated");
                              }}>Escalate</button>
                          </div>
                        ) : <Badge kind={statusTone(h.disposition)}>{h.disposition}</Badge>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}

        {tab === "ubo" && (
          <div role="tabpanel" id="tabpanel-ubo" aria-labelledby="tab-ubo">
            <div className="sub" style={{ marginBottom: 8 }}>
              Effective ownership via path multiplication; ≥10% flagged UBO; ≥25% is a controlling stake; low-confidence routed to review.
              <InfoDot text="The graph is the ownership structure you declare below — not pulled from any registry and not AI-generated. The backend runs a deterministic ownership roll-up on it." />
            </div>
            <div className="prov-chips" style={{ marginBottom: 8 }}>
              <DeterministicBadge label="DETERMINISTIC ROLL-UP" />
              <Unchanged label="COMPUTED FIGURES · NO AI" />
            </div>

            {/* Visual ownership graph — the deterministic computed structure (centerpiece). */}
            {graph.loading ? <div className="loading" /> : graphNodes.length > 0 ? (
              <>
                <UboGraphView nodes={graphNodes} edges={graphEdges} />
                <div className="prov-chips ubo-legend" style={{ marginTop: 8 }}>
                  <span className="ubo-tag t-root">ROOT</span>
                  <span className="ubo-tag t-entity">ENTITY</span>
                  <span className="ubo-tag t-person">PERSON</span>
                  <span className="ubo-tag ubo">UBO ≥10%</span>
                  <span className="ubo-tag control">CONTROL ≥25%</span>
                  <span className="ubo-tag review">REVIEW</span>
                </div>
                {/* Compact computed roll-up, deterministic — mirrors the graph's figures. */}
                <div className="scroll-x" style={{ marginTop: 10 }}>
                  <table>
                    <thead><tr><th>Node</th><th>Type</th><th className="num">Effective %</th><th>Flags</th></tr></thead>
                    <tbody>
                      {graphNodes.map((n: any) => (
                        <tr key={n.nodeKey}>
                          <td>{n.name} <small className="prov">{n.nodeKey}</small></td>
                          <td>{n.nodeType}</td>
                          <td className="num">{n.nodeType === "PERSON" ? ((n.effectiveOwnership || 0) * 100).toFixed(1) + "%" : "—"}</td>
                          <td>
                            {n.ubo && <Badge kind="warn">UBO</Badge>}{" "}
                            {(n.effectiveOwnership || 0) >= 0.25 && <Badge kind="info">CONTROL ≥25%</Badge>}{" "}
                            {n.needsReview && <Badge kind="bad">review</Badge>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <EmptyState glyph="◔" title="No resolved ownership graph yet"
                sub="Declare the ownership structure below and click “Resolve UBO graph” to compute effective ownership deterministically." />
            )}

            <div className="spacer" />

            {/* Guided declaration — friendlier than the raw tables. */}
            <div className="flexbetween" style={{ marginBottom: 4 }}>
              <b style={{ fontSize: 13 }}>Declare ownership structure</b>
              <span className="sub"><SimChip label="SAMPLE" title="Placeholder ownership structure to edit — not real data." /> edit before resolving</span>
            </div>
            <div className="card" style={{ margin: "0 0 10px" }}>
              <div className="sub" style={{ marginBottom: 6 }}>
                Add an owner
                <InfoDot text="Add a person or entity and the existing party it holds a stake in. This appends a party (if the name is new) and an ownership link; click Resolve to recompute effective ownership deterministically." />
              </div>
              <div className="grid cols-2">
                <Field label="Owner name">
                  <input value={owner.name} onChange={(e) => setOwner({ ...owner, name: e.target.value })} placeholder="Person or entity name" />
                </Field>
                <Field label="Type">
                  <Select value={owner.type} onChange={(v) => setOwner({ ...owner, type: (v as "PERSON" | "ENTITY") || "PERSON" })}
                    autoSingle={false} options={[{ code: "PERSON", label: "Person" }, { code: "ENTITY", label: "Entity" }]} />
                </Field>
                <Field label="Country">
                  <CodeSelect domain="COUNTRY" value={owner.country} onChange={(v) => setOwner({ ...owner, country: v })} />
                </Field>
                <Field label="Owns (existing party)" hint="The declared party this owner holds a stake in">
                  <Select value={owner.child} onChange={(v) => setOwner({ ...owner, child: v })}
                    autoSingle={false} placeholder="— select party —" options={ownerTargets} />
                </Field>
                <Field label="Ownership %" hint="0–100 (stored as a fraction)">
                  <input type="number" min={0} max={100} step={1} value={owner.pct}
                    onChange={(e) => setOwner({ ...owner, pct: e.target.value })} placeholder="e.g. 60" />
                </Field>
              </div>
              <div className="btnrow" style={{ marginTop: 8 }}>
                <Button kind="subtle" onClick={addOwner}>+ Add owner</Button>
              </div>
            </div>

            {/* Advanced power-user editor: the raw parties + links tables (preserved verbatim). */}
            <details className="ubo-advanced">
              <summary>Advanced (edit raw parties &amp; links)</summary>
              <div className="sub" style={{ margin: "8px 0 4px" }}>
                Parties
                <InfoDot text="Every party in the ownership chain: the counterparty itself (ROOT), intermediate holding entities (ENTITY) and natural-person promoters (PERSON). Confidence 0–1 is how certain the declared identity is; low-confidence persons are routed to review." />
              </div>
              <div className="scroll-x">
                <table className="ubo-edit">
                  <thead><tr><th>Key</th><th>Name</th><th>Type</th><th>Country</th><th className="num">Confidence</th><th aria-label="remove" /></tr></thead>
                  <tbody>
                    {uboNodes.map((n, i) => (
                      <tr key={i}>
                        <td><input value={n.key} onChange={(e) => patchNode(i, { key: e.target.value.replace(/\s+/g, "") })} placeholder="KEY" /></td>
                        <td><input value={n.name} onChange={(e) => patchNode(i, { name: e.target.value })} placeholder="Legal / person name" /></td>
                        <td>
                          <select value={n.type} onChange={(e) => patchNode(i, { type: e.target.value as UboNode["type"] })}>
                            <option value="ROOT">ROOT</option>
                            <option value="ENTITY">ENTITY</option>
                            <option value="PERSON">PERSON</option>
                          </select>
                        </td>
                        <td><input value={n.country} onChange={(e) => patchNode(i, { country: e.target.value })} placeholder="IN" /></td>
                        <td className="num"><input type="number" min={0} max={1} step={0.05} value={n.confidence}
                          onChange={(e) => patchNode(i, { confidence: Number(e.target.value) })} /></td>
                        <td><button className="btn subtle iconbtn" aria-label="Remove party"
                          onClick={() => { setUboNodes((ns) => ns.filter((_, j) => j !== i)); }}>✕</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Button kind="subtle" onClick={() => setUboNodes((ns) => [...ns, { key: "", name: "", type: "PERSON", country: c.country || "IN", confidence: 0.9 }])}>+ Add party</Button>

              <div className="sub" style={{ margin: "14px 0 4px" }}>
                Ownership links
                <InfoDot text="A directed “parent owns child” link with the ownership fraction (0–1, e.g. 0.6 = 60%). Effective ownership is the deterministic product of fractions along every path to a party; ≥10% flags a UBO." />
              </div>
              <div className="scroll-x">
                <table className="ubo-edit">
                  <thead><tr><th>Parent (owner)</th><th>Child (owned)</th><th className="num">Ownership</th><th aria-label="remove" /></tr></thead>
                  <tbody>
                    {uboEdges.map((ed, i) => (
                      <tr key={i}>
                        <td>
                          <select value={ed.parent} onChange={(e) => patchEdge(i, { parent: e.target.value })}>
                            <option value="">— select —</option>
                            {uboNodes.map((n, j) => <option key={j} value={n.key}>{n.key || "(unnamed)"}</option>)}
                          </select>
                        </td>
                        <td>
                          <select value={ed.child} onChange={(e) => patchEdge(i, { child: e.target.value })}>
                            <option value="">— select —</option>
                            {uboNodes.map((n, j) => <option key={j} value={n.key}>{n.key || "(unnamed)"}</option>)}
                          </select>
                        </td>
                        <td className="num"><input type="number" min={0} max={1} step={0.05} value={ed.ownershipPct}
                          onChange={(e) => patchEdge(i, { ownershipPct: Number(e.target.value) })} /></td>
                        <td><button className="btn subtle iconbtn" aria-label="Remove link"
                          onClick={() => { setUboEdges((es) => es.filter((_, j) => j !== i)); }}>✕</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Button kind="subtle" onClick={() => setUboEdges((es) => [...es, { parent: "", child: "", ownershipPct: 0 }])}>+ Add link</Button>
            </details>

            <div className="spacer" />
            <Button onClick={resolveUboGraph}>Resolve UBO graph</Button>
          </div>
        )}

        {tab === "fetch" && (
          <div role="tabpanel" id="tabpanel-fetch" aria-labelledby="tab-fetch">
            <AutoFetch id={id} actor={actor} notify={notify} />
          </div>
        )}

        {tab === "borrower" && (
          <div role="tabpanel" id="tabpanel-borrower" aria-labelledby="tab-borrower">
            <ProfileMeter completeness={completeness} />
            {/* AI EXTRACTS → HUMAN CONFIRMS: doc-intel autofill for the borrower profile. Advisory,
                editable, nothing auto-committed — it only pre-fills the editable state; the human
                reviews and clicks Save. Fields already typed are never clobbered. */}
            <div className="card" style={{ margin: "0 0 12px", background: "var(--ai-soft)", borderStyle: "dashed" }}>
              <div className="flexbetween" style={{ alignItems: "flex-start" }}>
                <div>
                  <div className="flexbetween" style={{ gap: 8, justifyContent: "flex-start" }}>
                    <b style={{ fontSize: 13 }}>Autofill profile from a document</b>
                    <GovFlow lane="deterministic" ai="PARSER EXTRACTS" human="HUMAN CONFIRMS" note="KYB doc · advisory · editable · nothing auto-committed" />
                  </div>
                  <div className="sub" style={{ marginTop: 4 }}>
                    Upload one or more KYB documents (PDF or text). The parser suggests identity,
                    constitution, contact and management fields - including the registered address
                    (added as an address row) and directors (added as key persons), merged
                    first-non-empty-wins. Review and Save to commit.
                  </div>
                </div>
                <MultiFileInput
                  accept=".pdf,.txt,.csv,.md,application/pdf,text/plain"
                  disabled={extractingProfile}
                  buttonLabel={extractingProfile ? "Extracting..." : "Choose documents"}
                  ariaLabel="Autofill profile documents"
                  onChange={(files) => { if (files.length) handleProfileExtractMulti(files); }}
                />
              </div>
              {profileDetected && (() => {
                // Advisory chips for values with NO profile field to fill (e.g. PAN / LEI) — shown
                // for the human's awareness only; not stored anywhere.
                const chips: { k: string; label: string; v: string }[] = [];
                const push = (k: string, label: string) => {
                  const v = extractField(profileDetected, k);
                  if (v != null && v !== "") chips.push({ k, label, v: String(v) });
                };
                push("pan", "PAN"); push("lei", "LEI");
                if (chips.length === 0) return null;
                return (
                  <div className="prov-chips" style={{ marginTop: 8 }}>
                    {/* `profileDetected` is set from counterparty.extractDoc - the deterministic
                        DocFieldExtractionService parser, audit.engine - not from any model. */}
                    <DeterministicBadge label="ALSO DETECTED · advisory (no profile field)" />
                    {chips.map((c) => <span key={c.k} className="prov-chip" title={c.v}>{c.label} · {c.v}</span>)}
                  </div>
                );
              })()}
            </div>
            <ProfileSuggestions reference={c.reference} onApply={applySuggestion} actor={actor} notify={notify} />
            <Tabs
              active={profileTab} onChange={setProfileTab}
              tabs={PROFILE_TAB_DEFS.map((d) => ({
                key: d.key,
                label: <ProfileTabLabel base={d.label} t={compByKey[d.key]} />,
              }))}
            />
            {!pform ? <div className="loading" /> : (
              <div role="tabpanel" id={`tabpanel-${profileTab}`} aria-labelledby={`tab-${profileTab}`}>
                {profileTab === "constitution" && (
                  <div className="grid cols-2">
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
                    <div className="grid cols-2">
                      {PF("addresses", "phone", "Phone", txt("phone"))}
                      {PF("addresses", "email", "Email", txt("email"))}
                      {PF("addresses", "website", "Website", txt("website"))}
                    </div>
                    {!isHidden("addresses", "addresses") && (
                      <>
                        <div className="sub" style={{ margin: "12px 0 4px" }}>Addresses{reqMark("addresses", "addresses")}</div>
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
                  <div className="grid cols-2">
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
                        <div className="sub" style={{ margin: "0 0 4px" }}>Key persons (directors · promoters · KMP){reqMark("management", "keyPersons")}</div>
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
                    <div className="grid cols-2" style={{ marginTop: 12 }}>
                      {PF("management", "statutoryAuditorName", "Statutory auditor name", txt("statutoryAuditorName"))}
                      {PF("management", "auditorFirm", "Auditor firm", txt("auditorFirm"))}
                      {PF("management", "auditorSince", "Auditor since", dte("auditorSince"))}
                      {PF("management", "auditQualificationNote", "Audit qualification note", area("auditQualificationNote"))}
                    </div>
                    <div style={{ marginTop: 8 }}>{PBool("management", "lastAuditQualified", "Last audit qualified")}</div>
                  </>
                )}

                {profileTab === "ownership" && (
                  <>
                    {!isHidden("ownership", "shareholding") && (
                      <>
                        <div className="sub" style={{ margin: "0 0 4px" }}>Shareholding pattern{reqMark("ownership", "shareholding")}</div>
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
                        <div className="sub" style={{ margin: "14px 0 4px" }}>Associates &amp; group entities{reqMark("ownership", "associates")}</div>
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
                    <div className="grid cols-2">
                      {PF("banking", "bankingArrangement", "Banking arrangement", code("bankingArrangement", "BANKING_ARRANGEMENT"))}
                      {PF("banking", "leadBank", "Lead bank", txt("leadBank"))}
                      {PF("banking", "dealingSince", "Dealing since", dte("dealingSince"))}
                      {PF("banking", "accountConductSummary", "Account conduct summary", area("accountConductSummary"))}
                    </div>
                    {!isHidden("banking", "existingFacilities") && (
                      <>
                        <div className="sub" style={{ margin: "12px 0 4px" }}>Existing facilities (other lenders){reqMark("banking", "existingFacilities")}</div>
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
                    <div className="grid cols-2" style={{ marginTop: 12 }}>
                      {PF("banking", "bureauName", "Bureau name", code("bureauName", "BUREAU_NAME"))}
                      {PF("banking", "bureauScore", "Bureau score", int("bureauScore"))}
                      {PF("banking", "bureauReportDate", "Bureau report date", dte("bureauReportDate"))}
                      {PF("banking", "defaulterStatus", "Defaulter status", code("defaulterStatus", "DEFAULTER_STATUS"))}
                    </div>
                    {!isHidden("banking", "externalRatings") && (
                      <>
                        <div className="sub" style={{ margin: "12px 0 4px" }}>External ratings{reqMark("banking", "externalRatings")}</div>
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
                    <div className="grid cols-2" style={{ marginTop: 12 }}>
                      {PF("banking", "pendingLitigation", "Pending litigation", area("pendingLitigation"))}
                    </div>
                    <div className="btnrow" style={{ marginTop: 8, gap: 16 }}>
                      {PBool("banking", "willfulDefaulter", "Wilful defaulter")}
                      {PBool("banking", "crilcReported", "CRILC reported")}
                      {PBool("banking", "statutoryDuesDefault", "Statutory dues default")}
                    </div>
                  </>
                )}

                {profileTab === "compliance" && (
                  <>
                    <div className="grid cols-2">
                      {PF("compliance", "fatcaStatus", "FATCA status", code("fatcaStatus", "FATCA_STATUS"))}
                      {PF("compliance", "crsStatus", "CRS status", code("crsStatus", "CRS_STATUS"))}
                      {PF("compliance", "taxResidencyCountry", "Tax residency country", code("taxResidencyCountry", "COUNTRY"))}
                      {PF("compliance", "msmeCategory", "MSME category", code("msmeCategory", "MSME_CATEGORY"))}
                      {PF("compliance", "prioritySectorCategory", "Priority-sector category", code("prioritySectorCategory", "PRIORITY_SECTOR_CATEGORY"))}
                      {PF("compliance", "customerRiskCategory", "Customer risk category", code("customerRiskCategory", "CUSTOMER_RISK_CATEGORY"))}
                    </div>
                    <div className="btnrow" style={{ marginTop: 8, gap: 16 }}>
                      {PBool("compliance", "prioritySector", "Priority sector")}
                      {PBool("compliance", "relatedPartyLending", "Related-party lending")}
                    </div>
                  </>
                )}

                <div className="btnrow" style={{ marginTop: 14, alignItems: "center" }}>
                  <Button onClick={saveProfile} busy={savingProfile}>Save {currentProfileTabLabel}</Button>
                  <span className="sub">Saves the full borrower profile · deterministic completeness, no AI in this path.</span>
                </div>
              </div>
            )}
            <DocumentsSection reference={c.reference} actor={actor} notify={notify} />
          </div>
        )}
      </Card>
    </div>
  );
}

export default function Counterparties() {
  const { actor, notify } = useApp();
  const list = useAsync(() => counterparty.list(), []);
  const segments = useCodes("SEGMENT");
  const sectors = useCodes("SECTOR");
  const countries = useCodes("COUNTRY");
  const jurisdictionsAsync = useAsync<any[]>(() => config.jurisdictions(), []);
  const jurisdictions = (jurisdictionsAsync.data || []) as any[];
  // RBI-only onboarding: the create paths offer India (IN-RBI) only — CBUAE is excluded
  // from onboarding (but remains available everywhere else, e.g. rule packs). If the
  // jurisdictions list is empty/unreachable, default to a single IN-RBI option.
  const onboardingJurisdictions: any[] = (() => {
    const filtered = jurisdictions.filter((j: any) => j.code !== "AE-CBUAE");
    return filtered.length ? filtered : [{ code: "IN-RBI" }];
  })();
  const [selId, setSelId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [pulling, setPulling] = useState(false);

  const sectorOpts = sectors.map((s) => ({ value: s.code, label: s.label }));
  const countryOpts = countries.map((s) => ({ value: s.code, label: s.label }));

  // The searchable picker replaces the old left-half list: one row per counterparty, keyed by the
  // numeric id (so the existing selId state + Detail(id) flow is unchanged); reference in meta.
  const pickerItems: EntityPickerItem[] = (list.data || []).map((c: any) => ({
    id: String(c.id),
    label: c.legalName,
    sublabel: [c.segment, isProspect(c) ? "PROSPECT" : c.kycStatus].filter(Boolean).join(" - "),
    meta: c.reference,
  }));

  return (
    <Workspace
      picker={
        <EntityPicker
          label="Counterparty"
          ariaLabel="Counterparty"
          placeholder="Search counterparties"
          loading={list.loading}
          items={pickerItems}
          value={selId != null ? String(selId) : null}
          onChange={(idStr) => setSelId(Number(idStr))}
        />
      }
      actions={
        <div className="btnrow">
          <Button kind="subtle" onClick={async () => {
            try { const r = await counterparty.reKycSweep(undefined, actor); notify(`Re-KYC sweep: ${r.flagged} of ${r.scanned} flagged`); list.reload(); }
            catch (e: any) { notify(e.message, true); }
          }}>Run re-KYC sweep</Button>
          <Button kind="subtle" onClick={() => setPulling(true)}>Pull borrower from CRM</Button>
          <QuickCreate
            buttonLabel="＋ Quick create"
            buttonKind="subtle"
            title="Quick-onboard a counterparty"
            sub="Fast path for a low-risk obligor. Use + New for the full form with risk flags."
            fields={[
              { name: "legalName", label: "Legal name", required: true, placeholder: "e.g. Meridian Steel Ltd" },
              { name: "segment", label: "Segment", type: "select", options: segments.map((s) => ({ value: s.code, label: s.label })) },
              { name: "jurisdiction", label: "Jurisdiction", type: "select", options: onboardingJurisdictions.map((j: any) => ({ value: j.code, label: j.code })) },
              { name: "sector", label: "Sector", type: "select", options: sectorOpts },
              { name: "country", label: "Country", type: "select", options: countryOpts },
            ]}
            submitLabel="Onboard"
            onSubmit={async (v) => {
              const cp = await counterparty.create({
                legalName: v.legalName.trim(), legalForm: "PRIVATE_LTD", registrationNo: "",
                jurisdiction: v.jurisdiction || "IN-RBI", segment: v.segment || "MID_CORPORATE",
                sector: v.sector || "MANUFACTURING", country: v.country || "IN",
                listedEntity: false, regulatedFi: false, pep: false, adverseMedia: false,
                highRiskJurisdiction: false, complexOwnership: false,
              }, actor);
              notify(`Onboarded ${cp.legalName} · CDD ${cp.cddTier}`);
              list.reload();
              setSelId(cp.id);
            }}
          />
          <Button kind="ghost" onClick={() => setCreating(true)}>New counterparty</Button>
        </div>
      }
    >
      {selId ? <Detail id={selId} onChange={() => list.reload()} actor={actor} notify={notify} /> :
        <Card>
          <EmptyState
            glyph="◴"
            title="Select a counterparty to open its profile"
            sub="Pick one from the search above, or use New counterparty to onboard an obligor - KYC/KYB, CDD tiering, UBO graph and screening live inside."
          />
        </Card>}

      {creating && (
        <CreateForm
          onClose={() => setCreating(false)}
          onDone={(id) => { setCreating(false); list.reload(); setSelId(id); }}
          actor={actor}
          notify={notify}
          onboardingJurisdictions={onboardingJurisdictions}
        />
      )}
      {pulling && (
        <PullBorrowerForm
          onClose={() => setPulling(false)}
          onDone={(id) => { list.reload(); if (id) setSelId(id); }}
          actor={actor}
          notify={notify}
        />
      )}
    </Workspace>
  );
}
