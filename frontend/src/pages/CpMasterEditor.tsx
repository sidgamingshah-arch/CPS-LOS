/* ============================================================================
   CP_MASTER authoring + the checker's finding view (Master Data, type CP_MASTER).

   A CP template is the pre-disbursement control a deal's CAD register is seeded from, keyed by
   facility type (recordKey) and narrowed by counterparty type (counterpartyTypes on a screen or a
   section). Nothing here is AI: the analysis is config-service's own deterministic
   CpConfigValidator, the same one the maker-submit and checker-approve gates run. The governed
   write path is unchanged — POST /api/masters/CP_MASTER → a DIFFERENT person approves.

   - CpMasterEditor    structured screen → section → item editor (the Advanced · raw JSON tab kept), with a
                       live dry-run Analyse panel (POST /api/cp-config/analyse, persists nothing).
   - CpPendingQueue    pending CP_MASTER records, each expanded to the checker's findings
                       (GET /api/cp-config/review/{id}); Approve stays disabled while the review says
                       approvable=false, or for the maker (SoD).
   - CpScreensPreview  the resolved screen tree for one facility type × counterparty type
                       (GET /api/cp-config/screens/{facilityType}).
   ============================================================================ */
import { useEffect, useMemo, useRef, useState } from "react";
import { config, cpConfig, masters } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, CodeSelect, DataTable, DeterministicBadge, Field, GateButton, HumanBadge,
  Notice, Panel, RefusalNotice, Select, Stat, StatGrid, StatusChip, Tabs, useAction, useAsync,
} from "../ui";
import { ADVANCED_RAW_TAB, JsonDiff, masterDecision, RationaleBox, RawJsonEditor } from "../config-forms";
import { sodReason } from "../authz";

export const CP_MASTER = "CP_MASTER";

const POPULATE_MODES = [
  { code: "PRE_POPULATED", label: "Pre-populated" },
  { code: "ON_REQUEST", label: "On request" },
  { code: "NOT_APPLICABLE", label: "Not applicable" },
];

type Finding = { severity: string; code: string; path: string; message: string };
type Analysis = {
  shape: string; screenCount: number; sectionCount: number; itemCount: number; mandatoryCount: number;
  editableCount: number; nonEditableCount: number; prePopulatedCount: number; onRequestCount: number;
  withTargetDaysCount: number; counterpartyTypes: string[]; screens: any[]; errors: Finding[]; warnings: Finding[];
};

const clone = (v: any) => JSON.parse(JSON.stringify(v ?? {}));
const tags = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

/* ------------------------------------------------------------------ analysis view */

/** The validator's tallies and findings — the same read a checker gets on review. Deterministic. */
export function CpAnalysisView({ a }: { a: Analysis }) {
  const findings = [...(a.errors || []), ...(a.warnings || [])];
  return (
    <div className="stack">
      <div className="row">
        <DeterministicBadge label="CONFIG VALIDATOR · DETERMINISTIC" />
        <StatusChip status={a.shape === "STRUCTURED" ? "INFO" : "DEFAULT"} label={`${a.shape} SHAPE`} />
        {(a.errors || []).length > 0
          ? <StatusChip status="BLOCKED" label={`${a.errors.length} ERROR(S)`} />
          : <StatusChip status="PASS" label="NO ERRORS" />}
        {(a.warnings || []).length > 0 && <StatusChip status="WARNING" label={`${a.warnings.length} WARNING(S)`} />}
      </div>
      <StatGrid>
        <Stat label="Screens" value={a.screenCount} />
        <Stat label="Sections" value={a.sectionCount} />
        <Stat label="Conditions" value={a.itemCount} />
        <Stat label="Mandatory" value={a.mandatoryCount} />
        <Stat label="Non-editable" value={a.nonEditableCount} />
        <Stat label="Pre-populated" value={a.prePopulatedCount} />
        <Stat label="On request" value={a.onRequestCount} />
        <Stat label="With target days" value={a.withTargetDaysCount} />
      </StatGrid>
      {(a.counterpartyTypes || []).length > 0 && (
        <div className="small muted">Counterparty types declared: <span className="mono">{a.counterpartyTypes.join(", ")}</span></div>
      )}
      {findings.length === 0
        ? <div className="muted small">The validator raised no findings.</div>
        : (
          <DataTable<Finding & { _k: string }> id="cp-findings" minimal={findings.length <= 12}
            rows={findings.map((f, i) => ({ ...f, _k: `${i}` }))} rowKey={(f) => f._k}
            columns={[
              // ERROR is a refusal at submit and at approve; WARNING is advice for the checker.
              { key: "severity", header: "Severity", nowrap: true,
                render: (f) => <StatusChip status={f.severity === "ERROR" ? "BLOCKED" : "WARNING"} label={f.severity} /> },
              { key: "code", header: "Finding", nowrap: true, render: (f) => <span className="mono small">{f.code}</span> },
              { key: "path", header: "Where", render: (f) => <span className="mono small">{f.path || "—"}</span> },
              { key: "message", header: "Message" },
            ]} />
        )}
    </div>
  );
}

/** The resolved screen → section → condition tree (validator output), read-only. */
function ScreenTree({ screens }: { screens: any[] }) {
  if (!screens || screens.length === 0) return <div className="muted small">No screens resolved.</div>;
  return (
    <div className="stack">
      {screens.map((s: any) => (
        <Panel key={s.key} title={<span><span className="ref">{s.key}</span> · {s.title || "untitled screen"}</span>}
          right={<span className="muted small">{(s.counterpartyTypes || []).length ? s.counterpartyTypes.join(", ") : "every counterparty type"}</span>}>
          {(s.sections || []).map((sec: any) => (
            <div key={sec.key} className="mt-8">
              <div className="small"><b>{sec.title || sec.key}</b> <span className="muted">· {sec.key}
                {(sec.counterpartyTypes || []).length ? ` · ${sec.counterpartyTypes.join(", ")}` : ""}</span></div>
              <DataTable<any> id="cp-tree-items" minimal rows={sec.items || []} rowKey={(it) => `${sec.key}:${it.code}`}
                empty="No conditions in this section."
                columns={[
                  { key: "code", header: "Code", nowrap: true, render: (it) => <span className="ref">{it.code}</span> },
                  { key: "title", header: "Condition" },
                  { key: "mandatory", header: "Mandatory", render: (it) => <StatusChip status={it.mandatory ? "ACTIVE" : "OPTIONAL"} label={it.mandatory ? "MANDATORY" : "OPTIONAL"} /> },
                  { key: "editable", header: "Desk may edit", render: (it) => (it.editable ? "yes" : "no") + (it.editableDeclared ? "" : " (default)") },
                  { key: "populateMode", header: "Populate", render: (it) => <span className="small">{String(it.populateMode || "").replace(/_/g, " ")}{it.populateModeDeclared ? "" : " (default)"}</span> },
                  { key: "targetDays", header: "Target days", align: "right", render: (it) => (it.targetDays == null ? "not set" : it.targetDays) },
                ]} />
            </div>
          ))}
        </Panel>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ structured editor */

/** Normalise any CP payload into an editable structured tree, keeping every unmodelled key. */
function toModel(payload: any): any {
  const p = clone(payload);
  if (!Array.isArray(p.screens) && Array.isArray(p.items)) {
    // A FLAT template is ONE implicit screen and ONE implicit section (CpConfigValidator); it stays
    // flat on save unless the author adds a second screen or section.
    return { __flat: true, ...p, screens: [{ key: "DEFAULT", title: "", sections: [{ key: "DEFAULT", title: "", items: p.items }] }], items: undefined };
  }
  if (!Array.isArray(p.screens)) p.screens = [];
  for (const s of p.screens) if (!Array.isArray(s.sections)) s.sections = [];
  return p;
}

/** The payload a model saves as: a still-flat model goes back to {items}; unknown keys survive. */
function fromModel(m: any): any {
  const out = clone(m);
  const flat = out.__flat && out.screens?.length === 1 && out.screens[0].sections?.length === 1
    && out.screens[0].key === "DEFAULT" && out.screens[0].sections[0].key === "DEFAULT";
  delete out.__flat;
  if (flat) {
    const items = out.screens[0].sections[0].items || [];
    delete out.screens;
    return { ...out, items };
  }
  if (out.items === undefined) delete out.items;
  return out;
}

function ItemRow({ it, onChange, onRemove }: { it: any; onChange: (p: any) => void; onRemove: () => void }) {
  return (
    <div className="cfgform-row">
      <div className="cfgform-row-fields">
        <Field label="Code" required><input value={it.code ?? ""} onChange={(e) => onChange({ code: e.target.value })} /></Field>
        <Field label="Title" required><input value={it.title ?? ""} onChange={(e) => onChange({ title: e.target.value })} /></Field>
        <Field label="Mandatory" hint="blocks drawdown while open (default yes)">
          <span className="ask-check"><label>
            <input type="checkbox" checked={it.mandatory !== false} aria-label="Mandatory"
              onChange={(e) => onChange({ mandatory: e.target.checked })} />
            <span className="small">{it.mandatory !== false ? "mandatory" : "optional"}</span>
          </label></span>
        </Field>
        <Field label="Desk may edit" hint="default yes">
          <span className="ask-check"><label>
            <input type="checkbox" checked={it.editable !== false} aria-label="Desk may edit"
              onChange={(e) => onChange({ editable: e.target.checked })} />
            <span className="small">{it.editable !== false ? "editable" : "locked"}</span>
          </label></span>
        </Field>
        <Field label="Populate mode" hint="blank = not declared (NOT APPLICABLE)">
          <Select value={it.populateMode ?? ""} onChange={(v) => onChange({ populateMode: v || undefined })}
            options={POPULATE_MODES} placeholder="(not declared)" autoSingle={false} ariaLabel="Populate mode" />
        </Field>
        <Field label="Target days" hint="blank = no target (never invented)">
          <input type="number" min={0} value={it.targetDays ?? ""}
            onChange={(e) => onChange({ targetDays: e.target.value === "" ? undefined : Number(e.target.value) })} />
        </Field>
      </div>
      <div className="cfgform-row-ctrls">
        <Button kind="danger" size="sm" ariaLabel="Remove condition" title="Remove condition" onClick={onRemove}>✕</Button>
      </div>
    </div>
  );
}

function StructuredEditor({ model, setModel }: { model: any; setModel: (m: any) => void }) {
  const screens: any[] = model.screens || [];
  const patch = (fn: (m: any) => void) => { const m = clone(model); fn(m); setModel(m); };
  const preservedTop = Array.isArray(model.items) ? model.items.length : 0;
  return (
    <div className="stack">
      {preservedTop > 0 && (
        <Notice kind="info">{preservedTop} top-level condition(s) sit beside the screens and are read as a trailing
          default screen. They are kept as they are; edit them on the {ADVANCED_RAW_TAB} tab.</Notice>
      )}
      {screens.map((s, si) => (
        <Panel key={si} title={`Screen ${si + 1}${s.key ? ` · ${s.key}` : ""}`}
          right={<Button kind="danger" size="sm" onClick={() => patch((m) => { m.screens.splice(si, 1); m.__flat = false; })}>Remove screen</Button>}>
          <div className="form-grid">
            <Field label="Screen key" required><input value={s.key ?? ""} onChange={(e) => patch((m) => { m.screens[si].key = e.target.value; })} /></Field>
            <Field label="Screen title"><input value={s.title ?? ""} onChange={(e) => patch((m) => { m.screens[si].title = e.target.value; })} /></Field>
            <Field label="Counterparty types" hint="CODE_VALUE SEGMENT codes, comma-separated; blank = every type">
              <input value={(s.counterpartyTypes || []).join(", ")}
                onChange={(e) => patch((m) => { const t = tags(e.target.value); if (t.length) m.screens[si].counterpartyTypes = t; else delete m.screens[si].counterpartyTypes; })} />
            </Field>
          </div>
          {Array.isArray(s.items) && s.items.length > 0 && (
            <Notice kind="info">{s.items.length} screen-level condition(s) beside these sections are kept as they are
              (read as a trailing default section); edit them on the {ADVANCED_RAW_TAB} tab.</Notice>
          )}
          {(s.sections || []).map((sec: any, ci: number) => (
            <div key={ci} className="cfgform-block mt-8">
              <div className="cfgform-block-head">
                <span className="cfgform-block-title">Section {ci + 1}{sec.key ? ` · ${sec.key}` : ""}</span>
                <Button kind="danger" size="sm" onClick={() => patch((m) => { m.screens[si].sections.splice(ci, 1); m.__flat = false; })}>Remove section</Button>
              </div>
              <div className="form-grid">
                <Field label="Section key" required><input value={sec.key ?? ""} onChange={(e) => patch((m) => { m.screens[si].sections[ci].key = e.target.value; })} /></Field>
                <Field label="Section title"><input value={sec.title ?? ""} onChange={(e) => patch((m) => { m.screens[si].sections[ci].title = e.target.value; })} /></Field>
                <Field label="Counterparty types" hint="narrows the screen's scope; blank = inherit">
                  <input value={(sec.counterpartyTypes || []).join(", ")}
                    onChange={(e) => patch((m) => { const t = tags(e.target.value); const x = m.screens[si].sections[ci]; if (t.length) x.counterpartyTypes = t; else delete x.counterpartyTypes; })} />
                </Field>
              </div>
              {(sec.items || []).map((it: any, ii: number) => (
                <ItemRow key={ii} it={it}
                  onChange={(p) => patch((m) => {
                    const x = m.screens[si].sections[ci].items[ii];
                    for (const [k, v] of Object.entries(p)) { if (v === undefined) delete x[k]; else x[k] = v; }
                  })}
                  onRemove={() => patch((m) => { m.screens[si].sections[ci].items.splice(ii, 1); })} />
              ))}
              <Button kind="subtle" size="sm" onClick={() => patch((m) => {
                const x = m.screens[si].sections[ci];
                x.items = [...(x.items || []), { code: "", title: "", mandatory: true }];
              })}>+ Add condition</Button>
            </div>
          ))}
          <div className="mt-8">
            <Button kind="subtle" size="sm" onClick={() => patch((m) => {
              m.screens[si].sections = [...(m.screens[si].sections || []), { key: "", title: "", items: [] }];
              m.__flat = false;
            })}>+ Add section</Button>
          </div>
        </Panel>
      ))}
      <div>
        <Button kind="ghost" size="sm" onClick={() => patch((m) => {
          m.screens = [...(m.screens || []), { key: "", title: "", sections: [{ key: "", title: "", items: [] }] }];
          m.__flat = false;
        })}>+ Add screen</Button>
      </div>
    </div>
  );
}

/**
 * Author a CP_MASTER version: structured editor + live dry-run analysis + maker submit. The analysis
 * is the validator the server runs at submit and at approve; a payload it refuses cannot be
 * submitted from here (the server would refuse it anyway).
 */
export function CpMasterEditor({ activeRecords, cloneFrom, onDone, onCancel }: {
  activeRecords: any[]; cloneFrom: any | null; onDone: () => void; onCancel: () => void;
}) {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const jurs = useAsync(() => config.jurisdictions(), []);
  const [recordKey, setRecordKey] = useState<string>(cloneFrom?.recordKey || "");
  const [jurisdiction, setJurisdiction] = useState<string>(cloneFrom?.jurisdiction || "");
  const [model, setModel] = useState<any>(() => toModel(cloneFrom?.payload || { screens: [{ key: "COMMON", title: "", sections: [{ key: "LEGAL", title: "", items: [] }] }] }));
  const [mode, setMode] = useState<"form" | "raw">("form");
  const [rawPayload, setRawPayload] = useState<any>(null);
  const [rawErrors, setRawErrors] = useState<Record<string, string>>({});
  const [rawKey, setRawKey] = useState(0);
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [analyseErr, setAnalyseErr] = useState<string | null>(null);

  const payload = useMemo(() => (mode === "raw" ? (rawPayload ?? fromModel(model)) : fromModel(model)), [mode, rawPayload, model]);
  const activeMatch = activeRecords.find((r) => r.recordKey === recordKey.trim() && (r.jurisdiction || "") === jurisdiction) || null;

  // Live dry run, debounced. POST /analyse persists nothing and carries no actor.
  const seq = useRef(0);
  useEffect(() => {
    if (mode === "raw" && Object.keys(rawErrors).length > 0) return;
    const my = ++seq.current;
    const t = setTimeout(() => {
      cpConfig.analyse({ recordKey: recordKey.trim() || undefined, jurisdiction: jurisdiction || undefined, payload })
        .then((a) => { if (my === seq.current) { setAnalysis(a); setAnalyseErr(null); } })
        .catch((e) => { if (my === seq.current) { setAnalyseErr(String(e?.message ?? e)); } });
    }, 400);
    return () => clearTimeout(t);
  }, [payload, recordKey, jurisdiction, mode, rawErrors]);

  const keyError = attempted && !recordKey.trim() ? "Facility type (record key) is required" : null;
  const errorCount = analysis?.errors?.length ?? 0;
  const blockReason = !recordKey.trim() ? "Name the facility type (record key) first"
    : mode === "raw" && Object.keys(rawErrors).length ? "The raw payload is not valid JSON"
    : !analysis ? (analyseErr ? "The analysis could not run — see the message above" : "Waiting for the analysis")
    : errorCount > 0 ? `Fix the ${errorCount} error(s) the analysis found — the server refuses them at submit`
    : activeMatch && !rationale.trim() ? "A change rationale is required when superseding the active version"
    : null;

  const submit = () => {
    setAttempted(true);
    if (blockReason) return;
    run(() => masters.submit(CP_MASTER, {
      recordKey: recordKey.trim(), ...(jurisdiction ? { jurisdiction } : {}), payload,
      ...(rationale.trim() ? { comment: rationale.trim() } : {}),
    }, actor), {
      success: (m: any) => `Submitted ${CP_MASTER}/${recordKey.trim()} v${m?.version ?? "?"} — a different person must approve it`,
      onDone: () => onDone(),
    });
  };

  return (
    <Card title={activeMatch ? `Edit CP template · ${activeMatch.recordKey} (supersedes v${activeMatch.version})` : "+ New CP template"}
      sub="Facility type × counterparty type. Submitting lands as PENDING APPROVAL; a different person approves after reading the same findings."
      right={<HumanBadge label="MAKER-CHECKER" />}>
      <div className="form-grid">
        <Field label="Facility type (record key)" required error={keyError}
          hint="exact key; the consumer's alias fallback is not applied here">
          <input value={recordKey} onChange={(e) => setRecordKey(e.target.value)} placeholder="e.g. TERM_LOAN" />
        </Field>
        <Field label="Jurisdiction override" hint="blank = the default for every jurisdiction">
          <Select value={jurisdiction} onChange={setJurisdiction} autoSingle={false} ariaLabel="Jurisdiction override"
            options={(jurs.data || []).map((j: any) => ({ code: j.code, label: `${j.code} · ${j.name ?? ""}` }))}
            placeholder="(default — no override)" />
        </Field>
      </div>
      {jurs.error && <Notice kind="warn">Jurisdictions unavailable ({jurs.error}) — only the default scope can be chosen.</Notice>}

      <div className="row mb-8">
        <Tabs active={mode} onChange={(k) => {
          if (k === mode) return;
          if (k === "raw") { setRawPayload(fromModel(model)); setRawErrors({}); setRawKey((x) => x + 1); setMode("raw"); }
          else if (Object.keys(rawErrors).length === 0 && rawPayload) { setModel(toModel(rawPayload)); setMode("form"); }
          else setMode("form");
        }} tabs={[{ key: "form", label: "Structured" }, { key: "raw", label: ADVANCED_RAW_TAB }]} />
        <span className="muted small">{mode === "form" ? "screen → section → condition" : "hand-edit the full payload"}</span>
      </div>
      {mode === "form"
        ? <StructuredEditor model={model} setModel={setModel} />
        : <RawJsonEditor initial={rawPayload ?? fromModel(model)} resetKey={rawKey} editorId="cp-master"
            onChange={(p, errs) => { setRawPayload(p); setRawErrors(errs); }} />}

      <Panel title="Analyse · dry run" right={<span className="muted small">persists nothing</span>}>
        {analyseErr && <Notice kind="err" title="The analysis could not run">{analyseErr}</Notice>}
        {analysis ? <CpAnalysisView a={analysis} /> : !analyseErr && <div className="muted small">Analysing…</div>}
      </Panel>

      {activeMatch && (
        <Panel title={`Diff vs active v${activeMatch.version}`}>
          <JsonDiff before={activeMatch.payload} after={payload} />
        </Panel>
      )}

      <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={!!activeMatch}
        label={activeMatch ? "Change rationale (required)" : "Rationale (optional for a new template)"} />
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
      <div className="btnrow">
        <GateButton allowed={!blockReason} reason={attempted ? blockReason : null} busy={busy} onClick={submit}>Submit for approval</GateButton>
        <Button kind="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ checker queue */

function CpPendingRow({ rec, reload }: { rec: any; reload: () => void }) {
  const { actor } = useApp();
  const { run, busy, refusal, refusalKind } = useAction();
  const review = useAsync<any>(() => cpConfig.review(rec.id), [rec.id]);
  const [open, setOpen] = useState(false);
  const sod = sodReason(actor, { maker: rec.maker, rule: "MAKER ≠ CHECKER" });
  const approvable = review.data?.approvable === true;
  const approveReason = sod
    ?? (review.loading ? "Loading the checker's findings…"
      : review.error ? "The findings could not be read — approve only after reading them"
      : !approvable ? `The validator found ${review.data?.analysis?.errors?.length ?? "blocking"} error(s) — the server refuses this approval`
      : !open ? "Open the findings before approving" : null);
  return (
    <Panel title={<span><span className="ref">{rec.recordKey}</span>{rec.jurisdiction ? ` · ${rec.jurisdiction}` : ""} · v{rec.version}</span>}
      right={<span className="muted small">by <span className="ref">{rec.maker}</span></span>}>
      {rec.comment && <div className="small"><span className="muted">Rationale:</span> {rec.comment}</div>}
      <div className="row mt-8">
        {review.data && <StatusChip status={approvable ? "PASS" : "BLOCKED"} label={approvable ? "APPROVABLE" : "NOT APPROVABLE"} />}
        <Button kind="ghost" size="sm" onClick={() => setOpen((o) => !o)}>{open ? "Hide findings" : "Show findings"}</Button>
        <GateButton size="sm" allowed={!approveReason} reason={approveReason} busy={busy}
          onClick={() => run((input) => masterDecision.approve(rec.id, actor, input?.note ? String(input.note) : undefined), {
            confirm: {
              title: `Approve CP template ${rec.recordKey} v${rec.version}`,
              body: "It becomes the active CP template for this facility type; new CAD registers seed from it.",
              confirmLabel: "Approve", fields: [{ name: "note", label: "Note (optional)", kind: "textarea" }],
            },
            success: "CP template approved — now active", reload,
          })}>Approve</GateButton>
        <GateButton size="sm" kind="danger" allowed={!sod} reason={sod} busy={busy}
          onClick={() => run((input) => masterDecision.reject(rec.id, actor, String(input?.reason ?? "")), {
            confirm: { title: `Reject CP template ${rec.recordKey} v${rec.version}`, tone: "danger", confirmLabel: "Reject",
              fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] },
            success: "Rejected", reload,
          })}>Reject</GateButton>
      </div>
      {refusal && <RefusalNotice message={refusal} kind={refusalKind ?? undefined} rule="MAKER ≠ CHECKER" />}
      {open && (
        <div className="mt-8">
          <AsyncState q={review} what="the checker's findings">
            {(r) => <CpAnalysisView a={r.analysis} />}
          </AsyncState>
        </div>
      )}
    </Panel>
  );
}

/** Pending CP_MASTER records with the checker's finding view (approve gated on approvable). */
export function CpPendingQueue({ items, reload }: { items: any[]; reload: () => void }) {
  return (
    <div className="pending-approvals">
      <div className="pa-head">
        <HumanBadge label="MAKER-CHECKER" />
        <StatusChip status="PENDING" label={`${items.length} PENDING`} />
        <span className="pa-title">CP templates · checker findings</span>
        <span className="muted small">SoD · MAKER ≠ CHECKER · approve only when the validator finds no error</span>
      </div>
      {items.length === 0
        ? <div className="muted pa-empty">No CP template is waiting for approval.</div>
        : items.map((r) => <CpPendingRow key={r.id} rec={r} reload={reload} />)}
    </div>
  );
}

/* ------------------------------------------------------------------ resolved-screen preview */

/** The ACTIVE template's resolved tree for one facility type × counterparty type. Read-only. */
export function CpScreensPreview({ facilityTypes }: { facilityTypes: string[] }) {
  const [facilityType, setFacilityType] = useState("");
  const [cpType, setCpType] = useState("");
  const [jur, setJur] = useState("");
  const jurs = useAsync(() => config.jurisdictions(), []);
  const q = useAsync<any>(() => (facilityType ? cpConfig.screens(facilityType, cpType || undefined, jur || undefined) : Promise.resolve(null)),
    [facilityType, cpType, jur]);
  return (
    <Card title="Preview resolved screens" sub="What a deal of this facility type × counterparty type seeds from the ACTIVE template. Exact key — the consumer's alias fallback is not applied."
      right={<DeterministicBadge label="RESOLVED · READ-ONLY" />}>
      <div className="form-grid">
        <Field label="Facility type">
          <Select value={facilityType} onChange={setFacilityType} options={facilityTypes} placeholder="Choose a facility type"
            autoSingle={false} ariaLabel="Facility type" />
        </Field>
        <Field label="Counterparty type" hint="blank = the whole tree, unnarrowed">
          <CodeSelect domain="SEGMENT" value={cpType} onChange={setCpType} placeholder="(every counterparty type)"
            applyMasterDefault={false} autoSingle={false} ariaLabel="Counterparty type" />
        </Field>
        <Field label="Jurisdiction" hint="blank = the default record">
          <Select value={jur} onChange={setJur} options={(jurs.data || []).map((j: any) => j.code)} placeholder="(default)"
            autoSingle={false} ariaLabel="Jurisdiction" />
        </Field>
      </div>
      {!facilityType ? <div className="muted small">Choose a facility type to resolve its screens.</div> : (
        <AsyncState q={q} what="the resolved screens" notFoundIsEmpty
          empty={{ title: `No active CP template for ${facilityType}`, sub: "Approve one above, or choose another facility type." }}>
          {(r: any) => {
            const findings: Finding[] = [...(r.errors || []), ...(r.warnings || [])];
            const findingsKind: "warn" | "err" = (r.errors || []).length ? "err" : "warn";
            return (
            <div className="stack">
              <div className="row small">
                <span>Resolved <span className="ref">{r.resolvedRecordKey}</span>{r.resolvedJurisdiction ? ` · ${r.resolvedJurisdiction}` : " · default"} · v{r.resolvedVersion}</span>
                <StatusChip status="INFO" label={`${r.applicableItemCount} OF ${r.declaredItemCount} CONDITIONS APPLY`} />
              </div>
              {findings.length > 0 && (
                <Notice kind={findingsKind} title="Validator findings on the active record">
                  <ul>{findings.map((f, i) => <li key={i}><span className="mono small">{f.code}</span> {f.message}</li>)}</ul>
                </Notice>
              )}
              <ScreenTree screens={r.screens} />
            </div>
            );
          }}
        </AsyncState>
      )}
    </Card>
  );
}
