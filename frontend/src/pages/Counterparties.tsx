import { useEffect, useState } from "react";
import { config, counterparty, fmt, initiation, masters, sourceIngest } from "../api";
import { useApp } from "../app-context";
import {
  AiBadge, Badge, Button, Card, type Col, DataTable, DeterministicBadge, EmptyState, Field, GovFlow,
  humanize, InfoDot, Modal, QuickCreate, SimChip, statusTone, Tabs, Unchanged, useAsync,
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

/* ============================================================================
   Extended borrower profile — a deep KYB profile edited across seven tabs. The
   profile itself is a flat, all-optional BorrowerProfileData object; the backend
   returns a DETERMINISTIC ProfileCompleteness alongside it that gates CDD sign-off
   (no AI in this path). Child records (addresses / key persons / shareholding /
   associates / facilities / ratings) reuse the exact .ubo-edit table idiom.
   ============================================================================ */

// Enum option sets from the backend contract (rendered verbatim in <select>s).
const PERSON_TYPES = ["DIRECTOR", "PROMOTER", "KMP"];
const HOLDER_CATEGORIES = ["PROMOTER", "PUBLIC", "INSTITUTIONAL", "FOREIGN", "GOVERNMENT", "OTHER"];
const RELATIONSHIP_TYPES = ["PARENT", "SUBSIDIARY", "ASSOCIATE", "JV", "RELATED_PARTY"];
const BANKING_ARRANGEMENTS = ["SOLE", "MULTIPLE", "CONSORTIUM"];
const BUREAU_NAMES = ["CIBIL_COMMERCIAL", "CRIF", "EXPERIAN"];
const RATING_AGENCIES = ["CRISIL", "ICRA", "CARE", "MOODYS", "SP", "FITCH"];
const DEFAULTER_STATUSES = ["NONE", "SMA0", "SMA1", "SMA2", "NPA"];
const MSME_CATEGORIES = ["MICRO", "SMALL", "MEDIUM", "NA"];
const RISK_CATEGORIES = ["LOW", "MEDIUM", "HIGH"];

// The seven extended-profile tabs, in order. Keys match ProfileCompleteness.tabs[].key.
const PROFILE_TAB_DEFS: { key: string; label: string }[] = [
  { key: "constitution", label: "Constitution" },
  { key: "addresses", label: "Addresses & Contact" },
  { key: "business", label: "Business" },
  { key: "management", label: "Management" },
  { key: "ownership", label: "Ownership & Group" },
  { key: "banking", label: "Banking & Credit" },
  { key: "compliance", label: "Compliance" },
];
const PROFILE_TAB_KEYS = PROFILE_TAB_DEFS.map((t) => t.key);

// A compact, editable child-record table — the exact .ubo-edit + .iconbtn + .scroll-x
// idiom the UBO structured editor uses. "+ Add" appends a blank row; ✕ removes one.
type CellKind = "text" | "number" | "date" | "select" | "bool";
type CellSpec = { key: string; header: string; kind?: CellKind; options?: string[] };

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
                      ) : s.kind === "date" ? (
                        <input type="date" value={v ?? ""} onChange={(e) => set(e.target.value || undefined)} />
                      ) : s.kind === "bool" ? (
                        <input type="checkbox" style={{ width: "auto" }} checked={!!v} onChange={(e) => set(e.target.checked)} />
                      ) : s.kind === "select" ? (
                        <select value={v ?? ""} onChange={(e) => set(e.target.value || undefined)}>
                          <option value="">—</option>
                          {(s.options || []).map((o) => <option key={o} value={o}>{o}</option>)}
                        </select>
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

export default function Counterparties() {
  const { actor, notify } = useApp();
  const list = useAsync(() => counterparty.list(), []);
  const segments = useCodes("SEGMENT");
  const sectors = useCodes("SECTOR");
  const countries = useCodes("COUNTRY");
  const jurisdictionsAsync = useAsync<any[]>(() => config.jurisdictions(), []);
  const jurisdictions = (jurisdictionsAsync.data || []) as any[];
  const [selId, setSelId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [pulling, setPulling] = useState(false);

  const cols: Col<any>[] = [
    {
      key: "legalName", header: "Name",
      render: (c) => (
        <>
          {c.legalName}
          {isProspect(c) && <> <Badge kind="warn">PROSPECT</Badge></>}
          <br /><small className="prov">{c.reference}</small>
        </>
      ),
      value: (c) => `${c.legalName ?? ""} ${c.reference ?? ""}`,
    },
    { key: "segment", header: "Segment" },
    {
      key: "cddTier", header: "CDD",
      render: (c) => <Badge kind={c.cddTier === "ENHANCED" ? "warn" : "info"}>{c.cddTier}</Badge>,
      value: (c) => c.cddTier ?? "",
    },
    {
      key: "kycStatus", header: "KYC",
      render: (c) => <Badge kind={statusTone(c.kycStatus)}>{c.kycStatus}</Badge>,
      value: (c) => c.kycStatus ?? "",
    },
  ];

  const sectorOpts = sectors.map((s) => ({ value: s.code, label: s.label }));
  const countryOpts = countries.map((s) => ({ value: s.code, label: s.label }));

  return (
    <div className="grid cols-2">
      <div className="grid">
        <Card title="Counterparties">
          <DataTable
            id="counterparties"
            initialSort={{ key: "id", dir: "desc" }}
            columns={cols}
            rows={list.data || []}
            rowKey={(c) => String(c.id)}
            onRowClick={(c) => setSelId(c.id)}
            toolbarRight={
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
                    { name: "jurisdiction", label: "Jurisdiction", type: "select", options: jurisdictions.map((j: any) => ({ value: j.code, label: j.code })) },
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
                <Button kind="ghost" onClick={() => setCreating(true)}>+ New</Button>
              </div>
            }
            empty={list.loading ? <div className="loading">Loading…</div> : <div className="muted">None yet — create one.</div>}
          />
        </Card>
      </div>

      <div>
        {selId ? <Detail id={selId} onChange={() => list.reload()} /> :
          <Card>
            <EmptyState
              glyph="◴"
              title="Select a counterparty to open its profile"
              sub="Pick one from the list on the left or use + New to onboard a new obligor — KYC/KYB, CDD tiering, UBO graph and screening live inside."
            />
          </Card>}
      </div>

      {creating && (
        <CreateForm
          onClose={() => setCreating(false)}
          onDone={(id) => { setCreating(false); list.reload(); setSelId(id); }}
        />
      )}
      {pulling && (
        <PullBorrowerForm
          onClose={() => setPulling(false)}
          onDone={(id) => { list.reload(); if (id) setSelId(id); }}
        />
      )}
    </div>
  );

  // Full onboarding form — a CENTERED modal (fixes the old inline form that opened far down the
  // page). Risk-flag checkboxes are rendered from the config-driven RISK_FLAG catalogue, each with
  // an inline "what it does" hint.
  function CreateForm({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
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

    // AI EXTRACTS → HUMAN CONFIRMS: upload a trade licence / MOA / AOA; the deterministic parser
    // returns SUGGESTED fields that PRE-FILL the form. Nothing is committed — the human edits and
    // submits. We only overwrite a field the parser actually found, never a value already typed.
    const handleExtract = async (file: File) => {
      setExtracting(true);
      try {
        const s = await counterparty.extractDoc(file, undefined, actor);
        setF((prev: any) => ({
          ...prev,
          legalName: s.legalName || prev.legalName,
          registrationNo: s.registrationNo || prev.registrationNo,
          cin: s.cin || prev.cin,
          gstin: s.gstin || prev.gstin,
        }));
        setDetected(s);
        notify(
          s.contentDerived
            ? "Fields pre-filled from the document — review & edit before onboarding"
            : "No fields recognised in the document — enter the details manually",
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
        {/* AI EXTRACTS → HUMAN CONFIRMS: optional doc upload that pre-fills the identity fields.
            Advisory only — nothing is committed until the human reviews and clicks Onboard. */}
        <div className="card" style={{ margin: "0 0 12px", background: "var(--ai-soft)", borderStyle: "dashed" }}>
          <div className="flexbetween" style={{ alignItems: "flex-start" }}>
            <div>
              <div className="flexbetween" style={{ gap: 8, justifyContent: "flex-start" }}>
                <b style={{ fontSize: 13 }}>Autofill from a document</b>
                <GovFlow ai="AI EXTRACTS" human="HUMAN CONFIRMS" note="trade licence · MOA · AOA — advisory, editable, never auto-committed" />
              </div>
              <div className="sub" style={{ marginTop: 4 }}>
                Upload a trade licence / MOA / AOA (PDF or text). The deterministic parser suggests
                the legal name, CIN, registration no and GSTIN from the document's own text — you
                still review, edit and submit.
              </div>
            </div>
            <label className="btn subtle" style={{ cursor: extracting ? "wait" : "pointer", whiteSpace: "nowrap" }}>
              {extracting ? "Extracting…" : "⇪ Upload document"}
              <input
                type="file"
                accept=".pdf,.txt,.csv,.md,application/pdf,text/plain"
                style={{ display: "none" }}
                disabled={extracting}
                onChange={(e) => { const file = e.target.files?.[0]; if (file) handleExtract(file); e.currentTarget.value = ""; }}
              />
            </label>
          </div>
          {detected && (detected.incorporationDate || detected.registeredAddress || (detected.directors || []).length > 0) && (
            <div className="prov-chips" style={{ marginTop: 8 }}>
              <AiBadge label="ALSO DETECTED · advisory (not stored)" />
              {detected.incorporationDate && <span className="prov-chip">incorporated · {detected.incorporationDate}</span>}
              {detected.registeredAddress && <span className="prov-chip">address · {detected.registeredAddress}</span>}
              {(detected.directors || []).length > 0 && <span className="prov-chip">directors · {detected.directors.join(", ")}</span>}
            </div>
          )}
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
          <Field label="Jurisdiction">
            <select value={f.jurisdiction} onChange={(e) => setF({ ...f, jurisdiction: e.target.value })}>
              {jurisdictions.map((j: any) => <option key={j.code} value={j.code}>{j.code}</option>)}
            </select>
          </Field>
          <Field label="Segment">
            <select value={f.segment} onChange={(e) => setF({ ...f, segment: e.target.value })}>
              {segments.map((s) => <option key={s.code} value={s.code}>{s.label}</option>)}
            </select>
          </Field>
          <Field label="Sector">
            <select value={f.sector} onChange={(e) => setF({ ...f, sector: e.target.value })}>
              {sectors.map((s) => <option key={s.code} value={s.code}>{s.label}</option>)}
            </select>
          </Field>
          <Field label="Country">
            <select value={f.country} onChange={(e) => setF({ ...f, country: e.target.value })}>
              {countries.map((s) => <option key={s.code} value={s.code}>{s.label}</option>)}
            </select>
          </Field>
          <Field label="Relationship Manager (RM)" required
            hint="Owning RM — drives coverage & segregation-of-duties. Defaults server-side to the creator if unset.">
            <select value={f.rmId} onChange={(e) => setF({ ...f, rmId: e.target.value })}>
              <option value="">— select RM —</option>
              {rmOptions.map((u) => <option key={u} value={u}>{u}</option>)}
            </select>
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
  function PullBorrowerForm({ onClose, onDone }: { onClose: () => void; onDone: (id?: number) => void }) {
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
        <GovFlow ai="CRM PULL" human="HUMAN PROMOTES → OBLIGOR"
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

  // Auto data fetch — advisory INPUTS pulled from (simulated) source systems (credit bureau + CRM).
  function AutoFetch({ id }: { id: number }) {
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
        right={<span className="btnrow"><SimChip title="Bureau + CRM pulls are simulated stand-ins by default (no external system). Live connectors wire in at deployment." /><AiBadge label="ADVISORY INPUT" /></span>}>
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

  function Detail({ id, onChange }: { id: number; onChange: () => void }) {
    const cp = useAsync(() => counterparty.get(id), [id]);
    const hits = useAsync(() => counterparty.screening(id), [id]);
    const ubo = useAsync(() => counterparty.ubo(id), [id]);
    const profileAsync = useAsync<any>(() => counterparty.profile(id), [id]);
    const [uboNodes, setUboNodes] = useState<UboNode[]>(SAMPLE_UBO_NODES);
    const [uboEdges, setUboEdges] = useState<UboEdge[]>(SAMPLE_UBO_EDGES);
    const [tab, setTab] = useState("profile");
    // Editable local copy of BorrowerProfileData, seeded from the loaded view and
    // re-seeded on every reload (so a save picks up server-side normalisation).
    const [pform, setPform] = useState<any>(null);
    const [savingProfile, setSavingProfile] = useState(false);
    useEffect(() => { if (profileAsync.data) setPform(profileAsync.data.profile || {}); }, [profileAsync.data]);
    const completeness = profileAsync.data?.completeness;

    const act = async (fn: () => Promise<any>, ok: string) => {
      try { await fn(); notify(ok); cp.reload(); hits.reload(); ubo.reload(); onChange(); }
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
      act(() => counterparty.resolveUbo(id, body, actor), "UBO resolved");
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
    const dte = (key: string) =>
      <input type="date" value={pform?.[key] ?? ""} onChange={(e) => setP(key, e.target.value || undefined)} />;
    const boolField = (key: string, label: string) => (
      <label className="inline" style={{ fontSize: 13 }}>
        <input type="checkbox" style={{ width: "auto" }} checked={!!pform?.[key]} onChange={(e) => setP(key, e.target.checked)} /> {label}
      </label>
    );
    const selField = (key: string, options: string[]) => (
      <select value={pform?.[key] ?? ""} onChange={(e) => setP(key, e.target.value || undefined)}>
        <option value="">— select —</option>
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    );
    const csvField = (key: string, ph?: string) => (
      <input
        value={Array.isArray(pform?.[key]) ? pform[key].join(", ") : (pform?.[key] ?? "")}
        onChange={(e) => setP(key, e.target.value.split(",").map((s) => s.trim()).filter(Boolean))}
        placeholder={ph}
      />
    );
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
    const currentProfileTabLabel = PROFILE_TAB_DEFS.find((d) => d.key === tab)?.label ?? "profile";

    const prospect = isProspect(c);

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
              { key: "screening", label: `Screening${(hits.data || []).length ? ` · ${hits.data!.length}` : ""}` },
              { key: "ubo", label: "UBO graph" },
              { key: "fetch", label: "Data fetch" },
              ...PROFILE_TAB_DEFS.map((d) => ({
                key: d.key,
                label: <ProfileTabLabel base={d.label} t={compByKey[d.key]} />,
              })),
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
                <ProspectActions id={id} c={c} act={act} />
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
                        <td><RationaleCell hit={h} onSaved={() => hits.reload()} /></td>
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
                Effective ownership via path multiplication; ≥10% flagged UBO; low-confidence routed to review.
                <InfoDot text="The graph is the ownership structure you declare below — not pulled from any registry and not AI-generated. The backend runs a deterministic ownership roll-up on it." />
              </div>
              {(ubo.data || []).length > 0 && (
                <table>
                  <thead><tr><th>Node</th><th>Type</th><th className="num">Effective %</th><th>Flags</th></tr></thead>
                  <tbody>
                    {ubo.data!.map((n: any) => (
                      <tr key={n.id}>
                        <td>{n.name} <small className="prov">{n.nodeKey}</small></td>
                        <td>{n.nodeType}</td>
                        <td className="num">{n.nodeType === "PERSON" ? (n.effectiveOwnership * 100).toFixed(1) + "%" : "—"}</td>
                        <td>{n.ubo && <Badge kind="warn">UBO</Badge>} {n.needsReview && <Badge kind="bad">review</Badge>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <div className="spacer" />
              {/* STRUCTURED ownership editor — replaces the old raw-JSON textarea. The human declares
                  parties + directed ownership links in a form; we assemble the {nodes,edges} the
                  deterministic backend roll-up expects. No JSON on screen. */}
              <div className="flexbetween" style={{ marginBottom: 4 }}>
                <b style={{ fontSize: 13 }}>Declared ownership structure</b>
                <span className="sub"><SimChip label="SAMPLE" title="Placeholder ownership structure to edit — not real data." /> edit before resolving</span>
              </div>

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

              <div className="spacer" />
              <Button onClick={resolveUboGraph}>Resolve UBO graph</Button>
            </div>
          )}

          {tab === "fetch" && (
            <div role="tabpanel" id="tabpanel-fetch" aria-labelledby="tab-fetch">
              <AutoFetch id={id} />
            </div>
          )}

          {PROFILE_TAB_KEYS.includes(tab) && (
            <div role="tabpanel" id={`tabpanel-${tab}`} aria-labelledby={`tab-${tab}`}>
              <ProfileMeter completeness={completeness} />
              {!pform ? <div className="loading" /> : (
                <>
                  {tab === "constitution" && (
                    <div className="grid cols-2">
                      <Field label="Incorporation date">{dte("incorporationDate")}</Field>
                      <Field label="Commencement date">{dte("commencementDate")}</Field>
                      <Field label="Registration authority">{txt("registrationAuthority")}</Field>
                      <Field label="Place of incorporation">{txt("placeOfIncorporation")}</Field>
                      <Field label="Ownership type" hint="e.g. Private / Public / Government / Foreign">{txt("ownershipType")}</Field>
                      <Field label="Listing status" hint="e.g. Listed / Unlisted">{txt("listingStatus")}</Field>
                      <Field label="Stock exchange">{txt("stockExchange")}</Field>
                      <Field label="Stock ticker">{txt("stockTicker")}</Field>
                      <Field label="Market cap">{num("marketCap")}</Field>
                      <Field label="Employee count">{int("employeeCount")}</Field>
                      <Field label="TAN">{txt("tan")}</Field>
                      <Field label="IEC">{txt("iec")}</Field>
                      <Field label="Udyam registration">{txt("udyamRegistration")}</Field>
                      <Field label="DUNS number">{txt("dunsNumber")}</Field>
                      <Field label="EPF number">{txt("epfNumber")}</Field>
                      <Field label="ESIC number">{txt("esicNumber")}</Field>
                      <Field label="SWIFT / BIC">{txt("swiftBic")}</Field>
                      <Field label="Regulatory licence no">{txt("regulatoryLicenceNo")}</Field>
                    </div>
                  )}

                  {tab === "addresses" && (
                    <>
                      <div className="grid cols-2">
                        <Field label="Phone">{txt("phone")}</Field>
                        <Field label="Email">{txt("email")}</Field>
                        <Field label="Website">{txt("website")}</Field>
                      </div>
                      <div className="sub" style={{ margin: "12px 0 4px" }}>Addresses</div>
                      <RecordTable
                        rows={rowsOf("addresses")}
                        specs={[
                          { key: "addressType", header: "Type" },
                          { key: "line1", header: "Line 1" },
                          { key: "line2", header: "Line 2" },
                          { key: "city", header: "City" },
                          { key: "state", header: "State" },
                          { key: "country", header: "Country" },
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

                  {tab === "business" && (
                    <div className="grid cols-2">
                      <Field label="Industry code type" hint="e.g. NIC / SIC / NAICS">{txt("industryCodeType")}</Field>
                      <Field label="Industry code">{txt("industryCode")}</Field>
                      <Field label="Nature of business">{area("natureOfBusiness")}</Field>
                      <Field label="Products / services">{area("productsServices")}</Field>
                      <Field label="Years in business">{int("yearsInBusiness")}</Field>
                      <Field label="Installed capacity">{txt("installedCapacity")}</Field>
                      <Field label="Capacity utilisation %">{num("capacityUtilisationPct")}</Field>
                      <Field label="Export %">{num("exportPct")}</Field>
                      <Field label="Key customers" hint="comma-separated">{csvField("keyCustomers")}</Field>
                      <Field label="Key suppliers" hint="comma-separated">{csvField("keySuppliers")}</Field>
                    </div>
                  )}

                  {tab === "management" && (
                    <>
                      <div className="sub" style={{ margin: "0 0 4px" }}>Key persons (directors · promoters · KMP)</div>
                      <RecordTable
                        rows={rowsOf("keyPersons")}
                        specs={[
                          { key: "personType", header: "Type", kind: "select", options: PERSON_TYPES },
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
                      <div className="grid cols-2" style={{ marginTop: 12 }}>
                        <Field label="Statutory auditor name">{txt("statutoryAuditorName")}</Field>
                        <Field label="Auditor firm">{txt("auditorFirm")}</Field>
                        <Field label="Auditor since">{dte("auditorSince")}</Field>
                        <Field label="Audit qualification note">{area("auditQualificationNote")}</Field>
                      </div>
                      <div style={{ marginTop: 8 }}>{boolField("lastAuditQualified", "Last audit qualified")}</div>
                    </>
                  )}

                  {tab === "ownership" && (
                    <>
                      <div className="sub" style={{ margin: "0 0 4px" }}>Shareholding pattern</div>
                      <RecordTable
                        rows={rowsOf("shareholding")}
                        specs={[
                          { key: "holderCategory", header: "Category", kind: "select", options: HOLDER_CATEGORIES },
                          { key: "holderName", header: "Holder" },
                          { key: "percentage", header: "%", kind: "number" },
                          { key: "pledgedPercentage", header: "Pledged %", kind: "number" },
                        ]}
                        onAdd={() => addRow("shareholding", { holderCategory: "PROMOTER", holderName: "", percentage: undefined, pledgedPercentage: undefined })}
                        onPatch={(i, patch) => patchRow("shareholding", i, patch)}
                        onRemove={(i) => removeRow("shareholding", i)}
                        addLabel="+ Add shareholder"
                      />
                      <div className="sub" style={{ margin: "14px 0 4px" }}>Associates &amp; group entities</div>
                      <RecordTable
                        rows={rowsOf("associates")}
                        specs={[
                          { key: "name", header: "Name" },
                          { key: "relationshipType", header: "Relationship", kind: "select", options: RELATIONSHIP_TYPES },
                          { key: "stakePct", header: "Stake %", kind: "number" },
                          { key: "country", header: "Country" },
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

                  {tab === "banking" && (
                    <>
                      <div className="grid cols-2">
                        <Field label="Banking arrangement">{selField("bankingArrangement", BANKING_ARRANGEMENTS)}</Field>
                        <Field label="Lead bank">{txt("leadBank")}</Field>
                        <Field label="Dealing since">{dte("dealingSince")}</Field>
                        <Field label="Account conduct summary">{area("accountConductSummary")}</Field>
                      </div>
                      <div className="sub" style={{ margin: "12px 0 4px" }}>Existing facilities (other lenders)</div>
                      <RecordTable
                        rows={rowsOf("existingFacilities")}
                        specs={[
                          { key: "lenderName", header: "Lender" },
                          { key: "facilityType", header: "Type" },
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
                      <div className="grid cols-2" style={{ marginTop: 12 }}>
                        <Field label="Bureau name">{selField("bureauName", BUREAU_NAMES)}</Field>
                        <Field label="Bureau score">{int("bureauScore")}</Field>
                        <Field label="Bureau report date">{dte("bureauReportDate")}</Field>
                        <Field label="Defaulter status">{selField("defaulterStatus", DEFAULTER_STATUSES)}</Field>
                      </div>
                      <div className="sub" style={{ margin: "12px 0 4px" }}>External ratings</div>
                      <RecordTable
                        rows={rowsOf("externalRatings")}
                        specs={[
                          { key: "agency", header: "Agency", kind: "select", options: RATING_AGENCIES },
                          { key: "rating", header: "Rating" },
                          { key: "outlook", header: "Outlook" },
                          { key: "ratedInstrument", header: "Instrument" },
                          { key: "ratingDate", header: "Date", kind: "date" },
                        ]}
                        onAdd={() => addRow("externalRatings", { agency: "CRISIL", rating: "", outlook: "", ratedInstrument: "", ratingDate: "" })}
                        onPatch={(i, patch) => patchRow("externalRatings", i, patch)}
                        onRemove={(i) => removeRow("externalRatings", i)}
                        addLabel="+ Add rating"
                      />
                      <div className="grid cols-2" style={{ marginTop: 12 }}>
                        <Field label="Pending litigation">{area("pendingLitigation")}</Field>
                      </div>
                      <div className="btnrow" style={{ marginTop: 8, gap: 16 }}>
                        {boolField("willfulDefaulter", "Wilful defaulter")}
                        {boolField("crilcReported", "CRILC reported")}
                        {boolField("statutoryDuesDefault", "Statutory dues default")}
                      </div>
                    </>
                  )}

                  {tab === "compliance" && (
                    <>
                      <div className="grid cols-2">
                        <Field label="FATCA status">{txt("fatcaStatus")}</Field>
                        <Field label="CRS status">{txt("crsStatus")}</Field>
                        <Field label="Tax residency country">{txt("taxResidencyCountry")}</Field>
                        <Field label="MSME category">{selField("msmeCategory", MSME_CATEGORIES)}</Field>
                        <Field label="Priority-sector category">{txt("prioritySectorCategory")}</Field>
                        <Field label="Customer risk category">{selField("customerRiskCategory", RISK_CATEGORIES)}</Field>
                      </div>
                      <div className="btnrow" style={{ marginTop: 8, gap: 16 }}>
                        {boolField("prioritySector", "Priority sector")}
                        {boolField("relatedPartyLending", "Related-party lending")}
                      </div>
                    </>
                  )}

                  <div className="btnrow" style={{ marginTop: 14, alignItems: "center" }}>
                    <Button onClick={saveProfile} busy={savingProfile}>Save {currentProfileTabLabel}</Button>
                    <span className="sub">Saves the full borrower profile · deterministic completeness, no AI in this path.</span>
                  </div>
                </>
              )}
            </div>
          )}
        </Card>
      </div>
    );
  }

  // Prospect-stage actions — the missing promotion step. A prospect can be promoted to an obligor
  // (initiation.approve) by a named human who differs from the creator (SoD, enforced server-side).
  function ProspectActions({ id, c, act }: { id: number; c: any; act: (fn: () => Promise<any>, ok: string) => Promise<void> }) {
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
  function RationaleCell({ hit, onSaved }: { hit: any; onSaved: () => void }) {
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
}
