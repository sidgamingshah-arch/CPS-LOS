/**
 * Ad-hoc report builder — pick a dataset, then DRAG fields from the palette into
 * the Rows / Measures / Filters zones (or use the keyboard "add" affordances).
 * Reorder within a zone by dragging; remove by dragging a chip back onto the
 * palette or clicking its ×. Run previews live. "Submit for approval" files a
 * REPORT_DEFINITION master draft (maker-checker via the existing master engine — a
 * checker approves it on Master Data). Figures are deterministic — the engine
 * aggregates the system-of-record book and stamps an audit event on every run.
 *
 * The drag-and-drop is purely a nicer way to assemble the SAME query object the
 * backend already accepts (see buildDefinition) — the report run/save payloads
 * are unchanged.
 *
 * The SAVED-REPORT RUNNER closes the other half of the loop: an approved
 * REPORT_DEFINITION is executed BY KEY (`GET /portfolio/api/reports/{key}/run`),
 * which loads the governed master server-side rather than trusting a definition
 * posted from the browser. The seeded RBI returns and the rating reports are real
 * saved definitions, so this is the regulatory-return runner too. "Load into
 * builder" copies an approved definition into the zones so it can be inspected or
 * used as the starting point for a new one — a load never runs and never mutates
 * the saved master. A focus `definition:<id|recordKey>` (routeForMaster) preselects it.
 */
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  masters, reports, savedReports, ReportDefinition, ReportResult, SavedReport,
} from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, CodeSelect, type Col, DataTable, DeterministicBadge, Field, GovFlow, HumanBadge,
  InfoDot, KeyValue, NavLink, Notice, PageHeader, RefusalNotice, Select, useAction, useAsync, useFocus,
} from "../ui";

type FieldMeta = { name: string; type: string; dimension: boolean; measure: boolean };
type DatasetMeta = {
  key: string; label: string; fields: FieldMeta[];
  aggregations: string[]; stringOps: string[]; numberOps: string[];
};
type FilterRow = { field: string; op: string; value: string };
type MeasureRow = { field: string; agg: string; as: string };

type Zone = "dim" | "measure" | "filter";
// The payload carried during an HTML5 drag: either a field from the palette, or
// an existing item within a zone (for reorder / drag-out-to-remove).
type DragItem = { source: "palette"; field: string } | { source: Zone; index: number };

const NUMERIC = (t: string) => t === "NUMBER" || t === "INT";

/** A result cell as the engine returned it — grouped digits, never re-rounded beyond 4 dp. */
const NUM = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4 });
const cell = (v: any) => (v == null ? <span className="muted">—</span> : typeof v === "number" ? NUM.format(v) : String(v));

function parseFilterValue(op: string, raw: string, field: FieldMeta | undefined) {
  if (op === "IN" || op === "NOT_IN") {
    return raw.split(",").map((s) => s.trim()).filter(Boolean)
      .map((s) => (field && NUMERIC(field.type) ? Number(s) : s));
  }
  if (op === "BETWEEN") {
    const parts = raw.split(",").map((s) => s.trim()).map(Number);
    return parts.length >= 2 ? [parts[0], parts[1]] : [0, 0];
  }
  if (field && NUMERIC(field.type)) return Number(raw);
  return raw;
}

// ---- pure array helpers for drag insert / reorder ----
function insertAt<T>(arr: T[], index: number, item: T): T[] {
  const copy = arr.slice();
  copy.splice(Math.max(0, Math.min(index, copy.length)), 0, item);
  return copy;
}
function arrayMove<T>(arr: T[], from: number, to: number): T[] {
  const copy = arr.slice();
  const [item] = copy.splice(from, 1);
  const target = from < to ? to - 1 : to; // account for the removal shift
  copy.splice(Math.max(0, Math.min(target, copy.length)), 0, item);
  return copy;
}

type ResultRow = Record<string, any> & { __key: string };

export default function ReportBuilder() {
  const { actor, notify } = useApp();
  const datasets = useAsync<DatasetMeta[]>(() => reports.datasets(), []);
  const dsList = datasets.data;
  const [datasetKey, setDatasetKey] = useState<string>("");
  const [title, setTitle] = useState("Ad-hoc report");
  const [dimensions, setDimensions] = useState<string[]>([]);
  const [measures, setMeasures] = useState<MeasureRow[]>(
    [{ field: "*", agg: "COUNT", as: "deals" }],
  );
  const [filters, setFilters] = useState<FilterRow[]>([]);
  const [sortBy, setSortBy] = useState<string>("");
  const [sortDir, setSortDir] = useState<"ASC" | "DESC">("DESC");
  const [limit, setLimit] = useState<number>(100);
  const [result, setResult] = useState<ReportResult | null>(null);
  // What produced `result` — so the Result card can never mislabel a saved run as a preview.
  const [resultSource, setResultSource] = useState<string>("");
  const [recordKey, setRecordKey] = useState("");
  const [saveTried, setSaveTried] = useState(false);
  const [submitted, setSubmitted] = useState<{ id: number; key: string } | null>(null);
  const preview = useAction();
  const savedRun = useAction();
  const submit = useAction();

  // ---- saved-report runner (ACTIVE REPORT_DEFINITION masters, executed by key) ----
  const saved = useAsync(() => savedReports.active(), []);
  const [savedKey, setSavedKey] = useState<string>("");

  // focus definition:<id | recordKey> — preselect that approved definition once the list is in.
  const focusDef = useFocus("definition");
  const focusApplied = useRef<string | null>(null);
  const [focusMissing, setFocusMissing] = useState<string | null>(null);
  useEffect(() => {
    if (!focusDef || focusApplied.current === focusDef || !saved.data) return;
    focusApplied.current = focusDef;
    const rec = saved.data.find((r) => String(r.id) === focusDef || r.recordKey === focusDef);
    if (rec) { setSavedKey(rec.recordKey); setFocusMissing(null); } else setFocusMissing(focusDef);
  }, [focusDef, saved.data]);

  // ---- drag-and-drop state ----
  // dragRef is the authoritative payload read on drop; the two states drive the
  // visual affordances (insertion caret + "drop to remove" hint).
  const dragRef = useRef<DragItem | null>(null);
  const [draggingItem, setDraggingItem] = useState(false);
  const [dropHint, setDropHint] = useState<{ zone: Zone; index: number } | null>(null);

  useEffect(() => {
    if (!datasetKey && (dsList || []).length > 0) setDatasetKey((dsList as any)[0].key);
  }, [dsList, datasetKey]);

  const dataset: DatasetMeta | null = useMemo(
    () => (dsList || []).find((d: any) => d.key === datasetKey) || null,
    [dsList, datasetKey],
  );

  const fieldByName = (n: string) => dataset?.fields.find((f) => f.name === n);

  function buildDefinition(): ReportDefinition {
    return {
      title,
      dataset: datasetKey,
      dimensions: dimensions,
      measures: measures.map((m) => ({ field: m.field, agg: m.agg, as: m.as || `${m.agg}_${m.field}` })),
      filters: filters.map((f) => ({
        field: f.field,
        op: f.op,
        value: parseFilterValue(f.op, f.value, fieldByName(f.field)),
      })),
      sort: sortBy ? [{ by: sortBy, dir: sortDir }] : [],
      limit,
    };
  }

  function run() {
    if (!datasetKey) return;
    const def = buildDefinition();
    void preview.run(() => reports.run(def, actor), {
      onDone: (r) => { setResult(r); setResultSource(`inline preview · ${title || "untitled"}`); },
    });
  }

  const keyError = saveTried && !recordKey.trim() ? "A record key is required to submit (e.g. sub_ig_by_segment)" : undefined;

  function saveDefinition() {
    setSaveTried(true);
    const key = recordKey.trim();
    if (!key) return;
    const payload = buildDefinition();
    void submit.run(() => masters.submit("REPORT_DEFINITION", { recordKey: key, payload }, actor), {
      success: (m: any) => `Submitted REPORT_DEFINITION/${key} for approval (id ${m?.id ?? "—"})`,
      onDone: (m: any) => { setSubmitted({ id: m?.id, key }); saved.reload(); },
    });
  }

  const savedRec: SavedReport | null = useMemo(
    () => (saved.data || []).find((r) => r.recordKey === savedKey) || null,
    [saved.data, savedKey],
  );

  /**
   * Execute the picked definition BY KEY. The definition is loaded from the governed master
   * SERVER-SIDE, so what runs is the approved version of record — not whatever this browser
   * happens to be holding.
   */
  function runSaved() {
    if (!savedKey) return;
    const rec = savedRec;
    void savedRun.run(() => savedReports.run(savedKey, actor), {
      onDone: (r) => {
        setResult(r);
        setResultSource(`saved definition · ${savedKey}${rec ? ` · v${rec.version}` : ""}`);
      },
    });
  }

  /**
   * Copy a saved definition into the builder zones. Read-only with respect to the master —
   * editing here and submitting under the SAME record key files a new version through
   * maker-checker like any other edit.
   */
  function loadSavedIntoBuilder() {
    const rec = savedRec;
    if (!rec) return;
    const def = rec.payload || ({} as ReportDefinition);
    if (def.dataset && !(dsList || []).some((d: any) => d.key === def.dataset)) {
      notify(`Dataset "${def.dataset}" is no longer registered — load it with care`, "err");
    }
    setDatasetKey(def.dataset || "");
    setTitle(def.title || rec.recordKey);
    setDimensions([...(def.dimensions || [])]);
    setMeasures(
      (def.measures || []).length > 0
        ? (def.measures || []).map((m) => ({ field: m.field, agg: m.agg, as: m.as }))
        : [{ field: "*", agg: "COUNT", as: "count" }],
    );
    setFilters((def.filters || []).map((f) => ({
      field: f.field,
      op: f.op,
      // Reverse of parseFilterValue: a list/tuple value round-trips as the CSV the editor takes.
      value: Array.isArray(f.value) ? f.value.join(", ") : String(f.value ?? ""),
    })));
    setSortBy(def.sort?.[0]?.by || "");
    setSortDir((def.sort?.[0]?.dir as "ASC" | "DESC") || "DESC");
    setLimit(typeof def.limit === "number" ? def.limit : 100);
    setRecordKey(rec.recordKey);
    notify(`Loaded ${rec.recordKey} (v${rec.version}) into the builder — nothing has run`);
  }

  // ---- zone mutations (shared by drag and the keyboard "add" buttons) ----
  function addToZone(zone: Zone, field: string, index: number) {
    const f = fieldByName(field);
    if (zone === "dim") {
      if (!f?.dimension) { notify(`"${field}" is a measure, not a dimension`, "err"); return; }
      setDimensions((prev) => (prev.includes(field) ? prev : insertAt(prev, index, field)));
    } else if (zone === "measure") {
      if (!f?.measure) { notify(`"${field}" can't be aggregated as a measure`, "err"); return; }
      const agg = f && NUMERIC(f.type) ? "SUM" : "COUNT";
      setMeasures((prev) => insertAt(prev, index, { field, agg, as: `${agg.toLowerCase()}_${field}` }));
    } else {
      const op = f && NUMERIC(f.type) ? (dataset?.numberOps?.[0] || "EQ") : (dataset?.stringOps?.[0] || "EQ");
      setFilters((prev) => insertAt(prev, index, { field, op, value: "" }));
    }
  }

  function reorder(zone: Zone, from: number, to: number) {
    if (from === to) return;
    if (zone === "dim") setDimensions((prev) => arrayMove(prev, from, to));
    else if (zone === "measure") setMeasures((prev) => arrayMove(prev, from, to));
    else setFilters((prev) => arrayMove(prev, from, to));
  }

  function removeItem(zone: Zone, index: number) {
    if (zone === "dim") setDimensions((prev) => prev.filter((_, i) => i !== index));
    else if (zone === "measure") setMeasures((prev) => prev.filter((_, i) => i !== index));
    else setFilters((prev) => prev.filter((_, i) => i !== index));
  }

  // ---- drag lifecycle ----
  function startPaletteDrag(e: React.DragEvent, field: string) {
    dragRef.current = { source: "palette", field };
    setDraggingItem(false);
    e.dataTransfer.effectAllowed = "copy";
    e.dataTransfer.setData("text/plain", field); // Firefox requires a payload to start a drag
  }
  function startItemDrag(e: React.DragEvent, zone: Zone, index: number) {
    dragRef.current = { source: zone, index };
    setDraggingItem(true);
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", `${zone}:${index}`);
  }
  function clearDrag() {
    dragRef.current = null;
    setDraggingItem(false);
    setDropHint(null);
  }

  function onZoneOver(e: React.DragEvent, zone: Zone, len: number) {
    if (!dragRef.current) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = dragRef.current.source === "palette" ? "copy" : "move";
    // Default to appending; an item's own handler (which stops propagation) refines the index.
    setDropHint((h) => (h && h.zone === zone && h.index === len ? h : { zone, index: len }));
  }
  function onItemOver(e: React.DragEvent, zone: Zone, index: number) {
    if (!dragRef.current) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = dragRef.current.source === "palette" ? "copy" : "move";
    setDropHint({ zone, index });
  }
  function onZoneDrop(e: React.DragEvent, zone: Zone, index: number) {
    e.preventDefault();
    e.stopPropagation();
    const d = dragRef.current;
    clearDrag();
    if (!d) return;
    if (d.source === "palette") addToZone(zone, d.field, index);
    else if (d.source === zone) reorder(zone, d.index, index);
    // cross-zone item drops are intentionally ignored (type constraints differ per zone).
  }
  function onPaletteDrop(e: React.DragEvent) {
    e.preventDefault();
    const d = dragRef.current;
    clearDrag();
    if (!d || d.source === "palette") return;
    removeItem(d.source, d.index); // dragged a zone chip back onto the palette → remove
  }


  // The engine's result as DataTable rows (sortable, CSV) — values verbatim, measures right-aligned.
  const resultCols: Col<ResultRow>[] = useMemo(() => (result?.columns ?? []).map((c) => ({
    key: c.key,
    header: c.label,
    align: c.role === "MEASURE" ? "right" as const : undefined,
    // Theme M: a null MEASURE is a figure the engine would not state (e.g. a money sum over two currencies) — it reads
    // "Not stated" on screen and in every export, never 0 or a blank.
    render: (r: ResultRow) => (c.role === "MEASURE" && r[c.key] == null ? <span className="muted">Not stated</span> : cell(r[c.key])),
    value: (r: ResultRow) => (c.role === "MEASURE" && r[c.key] == null ? "Not stated" : (r[c.key] ?? "")) as string | number,
  })), [result]);
  // Theme M: what the engine says about the result — the reader's scope, each money measure's currency, its warnings.
  const resultNotes: string[] = useMemo(() => {
    if (!result) return [];
    const out: string[] = [];
    if (result.scope) out.push(`Scope: ${result.scope === "OWN_BOOK" ? "your own book" : result.scope === "BANKWIDE" ? "bank-wide" : result.scope === "OWN_UNIT" ? "your unit (the deals booked in it and below it)" : result.scope}.`);
    for (const [k, v] of Object.entries(result.currencies ?? {})) {
      const label = result.columns.find((c) => c.key === k)?.label ?? k;
      out.push(v === "PER_ROW" ? `${label}: each row in its own currency (the currency is a dimension).`
        : v === "MIXED" ? `${label}: Not stated where the rows are in more than one currency.`
        : v === "NOT_STATED" ? `${label}: the currency is not stated.` : `${label}: ${v}.`);
    }
    for (const w of result.warnings ?? []) out.push(w);
    return out;
  }, [result]);
  const resultRows: ResultRow[] = useMemo(() => (result?.rows ?? []).map((row, i) => {
    const o: ResultRow = { __key: String(i) };
    (result?.columns ?? []).forEach((c, j) => { o[c.key] = row[j]; });
    return o;
  }), [result]);
  const totals = result
    ? result.columns.filter((c) => c.role === "MEASURE" && result.totals?.[c.key] !== undefined)
      .map((c) => [c.label, result.totals[c.key] == null ? <span className="muted">Not stated</span> : cell(result.totals[c.key])] as [React.ReactNode, React.ReactNode])
    : [];

  const fields = dataset?.fields || [];

  // A thin insertion caret rendered before item `i` (or at the end) of a zone
  // while a compatible drag hovers it.
  const caretAt = (zone: Zone, i: number) =>
    dropHint && dropHint.zone === zone && dropHint.index === i
      ? <div className={`rb-caret ${zone === "dim" ? "v" : "h"}`} aria-hidden="true" />
      : null;

  const typeTag = (t: string) => <span className={`rb-type ${NUMERIC(t) ? "num" : "str"}`}>{t}</span>;

  const sortOptions = [
    ...measures.map((m) => ({ code: m.as, label: `${m.as} (measure)` })),
    ...dimensions.map((d) => ({ code: d, label: `${d} (row)` })),
  ].filter((o, i, all) => o.code && all.findIndex((x) => x.code === o.code) === i);

  return (
    <div className="grid">
      <PageHeader
        lanes={["human", "det"]}
        laneLabels={{ human: "MAKER-CHECKER", det: "DETERMINISTIC · REPORT" }}
        status={<GovFlow lane="human" ai="ANALYST DEFINES" human="CHECKER APPROVES DEFINITION" note="FIGURES DETERMINISTIC" />}
        actions={
          <NavLink to="masters" opts={{ focus: "type:REPORT_DEFINITION" }} kind="button"
            title="Pending and approved REPORT_DEFINITION records on Master Data">Definitions on Master Data</NavLink>
        }
      />

      <Card
        title="Saved reports"
        sub="Approved REPORT_DEFINITION masters, executed BY KEY — the server loads the governed definition, so what runs is the version of record. Includes the seeded RBI regulatory returns and the rating reports."
        right={<HumanBadge label="MAKER-CHECKER" />}
      >
        {focusMissing && (
          <Notice kind="warn" title={`Record ${focusMissing} not found`}>
            No approved definition has that id or key. If it is still pending approval, it is on{" "}
            <NavLink to="masters" opts={{ focus: `record:${focusMissing}` }}>Master Data</NavLink>.
          </Notice>
        )}
        <AsyncState
          q={saved}
          what="saved report definitions"
          isEmpty={(rows) => rows.length === 0}
          empty={{
            title: "No approved definitions yet",
            sub: "Build one below and submit it for approval — it appears here once a checker approves it on Master Data (SoD: approver ≠ maker).",
            action: <NavLink to="masters" opts={{ focus: "type:REPORT_DEFINITION" }} kind="button">Open Master Data</NavLink>,
          }}
        >
          {(rows) => (
            <>
              <div className="form-grid">
                <Field label="Saved report">
                  <Select value={savedKey} onChange={setSavedKey} placeholder="Pick a saved report" autoSingle={false}
                    ariaLabel="Saved report"
                    options={rows.map((r) => ({ code: r.recordKey, label: `${r.recordKey} — ${r.payload?.title || "(untitled)"}` }))} />
                </Field>
              </div>
              <div className="row">
                <Button busy={savedRun.busy} disabled={!savedKey} onClick={runSaved}>Run saved report</Button>
                <Button kind="subtle" disabled={!savedRec} onClick={loadSavedIntoBuilder}>Load into builder</Button>
                <Badge kind="info">{`${rows.length} active`}</Badge>
              </div>
              {savedRun.refusal && <RefusalNotice message={savedRun.refusal} kind={savedRun.refusalKind ?? undefined} />}
              {savedRec && (
                <div className="mt-12">
                  <KeyValue keyPrefix="saved" items={[
                    ["Title", savedRec.payload?.title || savedRec.recordKey],
                    ["Version", `v${savedRec.version}`],
                    ...(savedRec.jurisdiction ? [["Jurisdiction", savedRec.jurisdiction] as [React.ReactNode, React.ReactNode]] : []),
                    ["Maker", savedRec.maker ?? <span className="muted">not stated</span>],
                    ["Checker", savedRec.checker ?? <span className="muted">not stated</span>],
                    ["Dataset", <span key="ds" className="mono">{savedRec.payload?.dataset || "—"}</span>],
                    ["Rows", <span key="dims" className="mono">{(savedRec.payload?.dimensions || []).join(", ") || "(none)"}</span>],
                    ["Measures", <span key="ms" className="mono">{(savedRec.payload?.measures || []).map((m) => `${m.agg}(${m.field}) as ${m.as}`).join(", ") || "(count)"}</span>],
                    ...((savedRec.payload?.filters || []).length > 0 ? [[
                      "Where",
                      <span key="wh" className="mono">{(savedRec.payload?.filters || [])
                        .map((f) => `${f.field} ${f.op} ${Array.isArray(f.value) ? f.value.join("|") : f.value}`).join(" AND ")}</span>,
                    ] as [React.ReactNode, React.ReactNode]] : []),
                  ]} />
                </div>
              )}
            </>
          )}
        </AsyncState>
      </Card>

      <Card title="Builder" sub="Drag fields into the zones (or use the + buttons). Run preview reruns the query; nothing is persisted until you submit it for approval.">
        <AsyncState
          q={datasets}
          what="the report datasets"
          isEmpty={(list) => (list ?? []).length === 0}
          empty={{ title: "No datasets registered", sub: "Add a DatasetSpec entry in portfolio-service to expose more." }}
        >
          {(list) => (
            <>
              <div className="form-grid">
                <Field label="Dataset">
                  <Select value={datasetKey} ariaLabel="Dataset" onChange={(v) => {
                    setDatasetKey(v);
                    setDimensions([]); setMeasures([{ field: "*", agg: "COUNT", as: "deals" }]);
                    setFilters([]); setSortBy(""); setResult(null); setResultSource("");
                  }}
                    options={list.map((d) => ({ code: d.key, label: d.label }))} />
                </Field>
                <Field label="Title">
                  <input value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Report title" />
                </Field>
              </div>

              <div className="rb-grid">
                {/* ---- Fields palette (drag source · drop-to-remove target) ---- */}
                <div
                  className={`rb-palette${draggingItem ? " removable" : ""}`}
                  onDragOver={(e) => { if (draggingItem) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; } }}
                  onDrop={onPaletteDrop}
                >
                  <div className="rb-palette-head">
                    <span>Fields</span>
                    <span className="sub">{fields.length} available</span>
                  </div>
                  <div className="rb-palette-list">
                    {fields.map((f) => (
                      <div
                        key={f.name}
                        className="rb-field"
                        draggable
                        onDragStart={(e) => startPaletteDrag(e, f.name)}
                        onDragEnd={clearDrag}
                        title="Drag into a zone — or use the + buttons"
                      >
                        <span className="rb-grip" aria-hidden="true">⠿</span>
                        <span className="rb-field-name">{f.name}</span>
                        {typeTag(f.type)}
                        <span className="rb-field-add">
                          {f.dimension && (
                            <button type="button" className="rb-add" title="Add to Rows / Dimensions"
                              aria-label={`Add ${f.name} to rows / dimensions`}
                              onClick={() => addToZone("dim", f.name, dimensions.length)}>+ Row</button>
                          )}
                          {f.measure && (
                            <button type="button" className="rb-add" title="Add to Measures"
                              aria-label={`Add ${f.name} to measures`}
                              onClick={() => addToZone("measure", f.name, measures.length)}>+ Σ</button>
                          )}
                          <button type="button" className="rb-add" title="Add to Filters"
                            aria-label={`Add ${f.name} to filters`}
                            onClick={() => addToZone("filter", f.name, filters.length)}>+ Filter</button>
                        </span>
                      </div>
                    ))}
                  </div>
                  <div className="rb-palette-foot">
                    {draggingItem ? "Drop here to remove" : "Drag a field right, or click +"}
                  </div>
                </div>

                {/* ---- Drop zones ---- */}
                <div className="rb-zones">
                  {/* Rows / Dimensions */}
                  <div
                    className={`rb-zone rb-zone-dims${dropHint?.zone === "dim" ? " over" : ""}`}
                    onDragOver={(e) => onZoneOver(e, "dim", dimensions.length)}
                    onDrop={(e) => onZoneDrop(e, "dim", dropHint?.zone === "dim" ? dropHint.index : dimensions.length)}
                  >
                    <div className="rb-zone-head">
                      <span className="rb-zone-dot dim" aria-hidden="true" />
                      <strong>Rows / Dimensions</strong>
                      <span className="sub">group by</span>
                      <Badge>{dimensions.length}</Badge>
                    </div>
                    <div className="rb-zone-body dims">
                      {dimensions.length === 0 && <div className="rb-empty">Drag dimension fields here to group rows.</div>}
                      {dimensions.map((name, i) => (
                        <Fragment key={name}>
                          {caretAt("dim", i)}
                          <div
                            className="rb-chip"
                            draggable
                            onDragStart={(e) => startItemDrag(e, "dim", i)}
                            onDragEnd={clearDrag}
                            onDragOver={(e) => onItemOver(e, "dim", i)}
                            onDrop={(e) => onZoneDrop(e, "dim", i)}
                          >
                            <span className="rb-grip" aria-hidden="true">⠿</span>
                            <span className="rb-field-name">{name}</span>
                            {typeTag(fieldByName(name)?.type || "STRING")}
                            <button type="button" className="rb-x" aria-label={`Remove ${name}`}
                              onClick={() => removeItem("dim", i)}>×</button>
                          </div>
                        </Fragment>
                      ))}
                      {caretAt("dim", dimensions.length)}
                    </div>
                  </div>

                  {/* Measures */}
                  <div
                    className={`rb-zone rb-zone-msr${dropHint?.zone === "measure" ? " over" : ""}`}
                    onDragOver={(e) => onZoneOver(e, "measure", measures.length)}
                    onDrop={(e) => onZoneDrop(e, "measure", dropHint?.zone === "measure" ? dropHint.index : measures.length)}
                  >
                    <div className="rb-zone-head">
                      <span className="rb-zone-dot msr" aria-hidden="true" />
                      <strong>Measures</strong>
                      <span className="sub">aggregations</span>
                      <Badge>{measures.length}</Badge>
                    </div>
                    <div className="rb-zone-body">
                      {measures.length === 0 && <div className="rb-empty">Drag numeric fields here, or add a COUNT(*).</div>}
                      {measures.map((m, i) => (
                        <Fragment key={i}>
                          {caretAt("measure", i)}
                          <div
                            className="rb-row"
                            onDragOver={(e) => onItemOver(e, "measure", i)}
                            onDrop={(e) => onZoneDrop(e, "measure", i)}
                          >
                            <span className="rb-grip" draggable
                              onDragStart={(e) => startItemDrag(e, "measure", i)} onDragEnd={clearDrag}
                              title="Drag to reorder" aria-label="Drag to reorder">⠿</span>
                            <Select value={m.agg} ariaLabel={`Aggregation ${i + 1}`}
                              onChange={(v) => { const arr = [...measures]; arr[i] = { ...m, agg: v }; setMeasures(arr); }}
                              options={dataset?.aggregations || []} />
                            <Select value={m.field} ariaLabel={`Measure field ${i + 1}`}
                              onChange={(v) => { const arr = [...measures]; arr[i] = { ...m, field: v }; setMeasures(arr); }}
                              options={[{ code: "*", label: "*" }, ...fields.filter((f) => f.measure).map((f) => ({ code: f.name, label: f.name }))]} />
                            <input placeholder="as (column name)" value={m.as} aria-label={`Measure ${i + 1} column name`}
                              onChange={(e) => { const arr = [...measures]; arr[i] = { ...m, as: e.target.value }; setMeasures(arr); }} />
                            <button type="button" className="rb-x" aria-label="Remove measure"
                              onClick={() => setMeasures(measures.filter((_, j) => j !== i))}>×</button>
                          </div>
                        </Fragment>
                      ))}
                      {caretAt("measure", measures.length)}
                      <div className="rb-zone-actions">
                        <Button kind="subtle" size="sm" onClick={() => setMeasures([...measures, { field: "*", agg: "COUNT", as: "count" }])}>
                          + COUNT(*)
                        </Button>
                      </div>
                    </div>
                  </div>

                  {/* Filters */}
                  <div
                    className={`rb-zone rb-zone-flt${dropHint?.zone === "filter" ? " over" : ""}`}
                    onDragOver={(e) => onZoneOver(e, "filter", filters.length)}
                    onDrop={(e) => onZoneDrop(e, "filter", dropHint?.zone === "filter" ? dropHint.index : filters.length)}
                  >
                    <div className="rb-zone-head">
                      <span className="rb-zone-dot flt" aria-hidden="true" />
                      <strong>Filters</strong>
                      <span className="sub">where</span>
                      <Badge>{filters.length}</Badge>
                    </div>
                    <div className="rb-zone-body">
                      {filters.length === 0 && <div className="rb-empty">Drag any field here to filter the book.</div>}
                      {filters.map((f, i) => {
                        const fld = fieldByName(f.field);
                        const ops = fld && NUMERIC(fld.type) ? (dataset?.numberOps || []) : (dataset?.stringOps || []);
                        return (
                          <Fragment key={i}>
                            {caretAt("filter", i)}
                            <div
                              className="rb-row"
                              onDragOver={(e) => onItemOver(e, "filter", i)}
                              onDrop={(e) => onZoneDrop(e, "filter", i)}
                            >
                              <span className="rb-grip" draggable
                                onDragStart={(e) => startItemDrag(e, "filter", i)} onDragEnd={clearDrag}
                                title="Drag to reorder" aria-label="Drag to reorder">⠿</span>
                              <Select value={f.field} ariaLabel={`Filter field ${i + 1}`}
                                onChange={(v) => { const arr = [...filters]; arr[i] = { ...f, field: v }; setFilters(arr); }}
                                placeholder="Pick a field"
                                options={fields.map((x) => ({ code: x.name, label: x.name }))} />
                              <Select value={f.op} ariaLabel={`Filter operator ${i + 1}`}
                                onChange={(v) => { const arr = [...filters]; arr[i] = { ...f, op: v }; setFilters(arr); }}
                                options={ops} />
                              <input placeholder="value (CSV for IN/BETWEEN)" value={f.value} aria-label={`Filter value ${i + 1}`}
                                onChange={(e) => { const arr = [...filters]; arr[i] = { ...f, value: e.target.value }; setFilters(arr); }} />
                              <button type="button" className="rb-x" aria-label="Remove filter"
                                onClick={() => setFilters(filters.filter((_, j) => j !== i))}>×</button>
                            </div>
                          </Fragment>
                        );
                      })}
                      {caretAt("filter", filters.length)}
                      <div className="rb-zone-actions">
                        <Button kind="subtle" size="sm"
                          onClick={() => setFilters([...filters, { field: dataset?.fields[0]?.name || "", op: "EQ", value: "" }])}>
                          + Blank filter
                        </Button>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <div className="form-grid mt-16">
                <Field label="Sort by" hint="a measure or a row field">
                  <Select value={sortBy} onChange={setSortBy} options={sortOptions} placeholder="No sort" autoSingle={false} ariaLabel="Sort by" />
                </Field>
                <Field label="Direction">
                  <CodeSelect domain="SORT_DIRECTION" value={sortDir} onChange={(v) => setSortDir(v as "ASC" | "DESC")} />
                </Field>
                <Field label="Row limit" hint="0 – 5000">
                  <input type="number" value={limit} min={0} max={5000} aria-label="Row limit"
                    onChange={(e) => setLimit(Number(e.target.value))} />
                </Field>
              </div>

              <div className="row mt-8">
                <Button busy={preview.busy} onClick={run} disabled={!datasetKey}>Run preview</Button>
              </div>
              {preview.refusal && <RefusalNotice message={preview.refusal} kind={preview.refusalKind ?? undefined} />}

              <div className="form-grid mt-16">
                <Field label="Record key" hint="the key a checker approves and the runner executes" error={keyError}>
                  <input placeholder="e.g. sub_ig_by_segment" value={recordKey} aria-label="Record key"
                    onChange={(e) => { setRecordKey(e.target.value); setSubmitted(null); }} />
                </Field>
              </div>
              <div className="row">
                <Button kind="subtle" busy={submit.busy} onClick={saveDefinition} disabled={!datasetKey}>Submit for approval</Button>
                <span className="small muted">Files a REPORT_DEFINITION draft; a different person approves it on Master Data.</span>
              </div>
              {submit.refusal && <RefusalNotice message={submit.refusal} kind={submit.refusalKind ?? undefined} />}
              {submitted && (
                <Notice kind="ok" lane="human" laneLabel="MAKER-CHECKER" title={`REPORT_DEFINITION/${submitted.key} is pending approval`}>
                  A checker other than you approves it on{" "}
                  <NavLink to="masters" opts={{ focus: "type:REPORT_DEFINITION" }}>Master Data</NavLink>; it then
                  appears under Saved reports above.
                </Notice>
              )}
            </>
          )}
        </AsyncState>
      </Card>

      {result && (
        <Card title="Result"
          sub={`${resultSource ? `${resultSource} · ` : ""}${result.returnedRows} of ${result.scannedRows} rows · deterministic — read-only.`}
          right={<DeterministicBadge label="DETERMINISTIC" />}>
          {resultNotes.length > 0 && (
            <ul className="small muted" data-report-notes>{resultNotes.map((n, i) => <li key={i}>{n}</li>)}</ul>
          )}
          <DataTable
            id={`reportbuilder.result.${result.datasetKey}`}
            exportTitle={result.datasetKey}
            exportNotes={resultNotes}
            columns={resultCols}
            rows={resultRows}
            rowKey={(r) => r.__key}
            initialPageSize={25}
            empty={<Notice kind="info" title="No rows">The filters returned an empty set.</Notice>}
          />
          {totals.length > 0 && (
            <div className="mt-12">
              <p className="small muted">
                Totals, as the engine returned them
                <InfoDot title="Totals" text="Computed by the report engine over every returned row; the browser does not re-sum them." />
              </p>
              <KeyValue keyPrefix="totals" items={totals} />
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
