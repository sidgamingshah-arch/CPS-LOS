/**
 * The inferred payload form (contract §8A): a config editor opens in a FORM, never raw JSON. For a
 * master / pack type with no curated schema the form is inferred from the payload itself plus a shape
 * merged from its sibling records (config-value-model.ts): scalars → typed inputs, lists of scalars →
 * chips, flat objects → a key-value map, nested objects → fieldsets, lists of objects → an editable
 * table. Anything it cannot edit safely is shown read-only, verbatim, with a pointer to the editor's
 * Advanced · raw JSON tab. The same sub-editors back SchemaForm's structured ("json") fields.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { Button, Field, Select, TableScroll, ValueView, humanizeKey } from "./ui";
import {
  JEntry, JNode, ValueKind, convertKind, countFixed, decodeRoot, dominantKind, emptyOfKind, encode, keyErrors,
  kindOf, leafError, nextId, template,
} from "./config-value-model";
import "./config-value-editor.css";

const KIND_OPTIONS = [
  { code: "str", label: "Text" }, { code: "num", label: "Number" },
  { code: "bool", label: "Yes / No" }, { code: "list", label: "List" },
];
const ADVANCED = "Advanced · raw JSON";

const isPlain = (v: unknown): v is Record<string, unknown> => v != null && typeof v === "object" && !Array.isArray(v);

/** The root node for a payload: the payload itself, or — for a new (empty) one — an empty template
 *  shaped like its siblings, so a new record shows the fields the others carry. */
export function rootNodeFor(initial: unknown, shape?: unknown): JNode {
  if (isPlain(initial) && Object.keys(initial).length > 0) return encode(initial, shape);
  if (initial == null || isPlain(initial)) {
    const t = isPlain(shape) ? template(shape) : null;
    return t && t.t === "obj" ? t : { t: "obj", entries: [], flat: true, omitEmpty: true };
  }
  return { t: "fixed", v: initial };
}

/* ------------------------------------------------------------------------------- leaf controls */

function TextControl({ n, onChange, label }: { n: Extract<JNode, { t: "str" }>; onChange: (n: JNode) => void; label: string }) {
  const long = n.raw.length > 80 || n.raw.includes("\n");
  return long
    ? <textarea rows={3} value={n.raw} aria-label={label} onChange={(e) => onChange({ ...n, raw: e.target.value })} />
    : <input value={n.raw} aria-label={label} placeholder={n.nullIfEmpty ? "(empty)" : undefined}
        onChange={(e) => onChange({ ...n, raw: e.target.value })} />;
}

function NumberControl({ n, onChange, label }: { n: Extract<JNode, { t: "num" }>; onChange: (n: JNode) => void; label: string }) {
  const err = leafError(n);
  return (
    <span className="jv-num-wrap">
      <input className="jv-num" inputMode="decimal" value={n.raw} aria-label={label} aria-invalid={err ? true : undefined}
        placeholder={n.nullIfEmpty ? "(empty)" : undefined} onChange={(e) => onChange({ ...n, raw: e.target.value })} />
      {err && <span className="jv-err">{err}</span>}
    </span>
  );
}

function BoolControl({ n, onChange, label }: { n: Extract<JNode, { t: "bool" }>; onChange: (n: JNode) => void; label: string }) {
  return (
    <span className="ask-check jv-bool">
      <label>
        <input type="checkbox" checked={!n.unset && n.v} aria-label={label}
          onChange={(e) => onChange({ t: "bool", v: e.target.checked })} />
        <span className="muted small">{n.unset ? "Not set" : n.v ? "Yes" : "No"}</span>
      </label>
    </span>
  );
}

/** A list of strings / numbers as removable chips plus an add box (Enter or the Add button). */
function ChipsEditor({ n, onChange, label }: { n: Extract<JNode, { t: "list" }>; onChange: (n: JNode) => void; label: string }) {
  const [draft, setDraft] = useState("");
  const draftBad = n.of === "num" && draft.trim() !== "" && !Number.isFinite(Number(draft.trim()));
  const add = () => {
    const s = draft.trim();
    if (!s || draftBad) return;
    onChange({ ...n, items: [...n.items, s] });
    setDraft("");
  };
  const err = leafError(n);
  return (
    <div className="jv-chips-editor" role="group" aria-label={label}>
      {n.items.length === 0 && <span className="muted small">No items</span>}
      {n.items.map((x, i) => (
        <span key={`${i}:${x}`} className="badge neutral jv-chip">
          <span>{x}</span>
          <Button kind="subtle" size="sm" className="jv-chip-x" ariaLabel={`Remove ${x}`} title={`Remove ${x}`}
            onClick={() => onChange({ ...n, items: n.items.filter((_, j) => j !== i) })}>×</Button>
        </span>
      ))}
      <span className="jv-chip-add">
        <input value={draft} aria-label={`Add to ${label}`} inputMode={n.of === "num" ? "decimal" : undefined}
          placeholder={n.of === "num" ? "add a number" : "add an item"} aria-invalid={draftBad ? true : undefined}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
        <Button kind="subtle" size="sm" disabled={!draft.trim() || draftBad} onClick={add}>Add</Button>
      </span>
      {(draftBad || err) && <span className="jv-err">{draftBad ? "Enter a number" : err}</span>}
    </div>
  );
}

/** A value the form does not edit: rendered for a human, kept verbatim, edited on the Advanced tab. */
function FixedView({ v }: { v: unknown }) {
  return (
    <div className="jv-fixed">
      <ValueView value={v} compact />
      <span className="muted small"> Kept as stored — edit it on the {ADVANCED} tab.</span>
    </div>
  );
}

/* ------------------------------------------------------------------------------------- map */

/** A flat object as key → value rows: rename a key, change a value's kind, add and remove entries. */
function MapEditor({ n, onChange, label }: { n: Extract<JNode, { t: "obj" }>; onChange: (n: JNode) => void; label: string }) {
  const kerr = keyErrors(n.entries);
  const set = (id: number, patch: Partial<JEntry>) =>
    onChange({ ...n, entries: n.entries.map((e) => (e.id === id ? { ...e, ...patch } : e)) });
  const remove = (id: number) => onChange({ ...n, entries: n.entries.filter((e) => e.id !== id) });
  const add = () => onChange({
    ...n, entries: [...n.entries, { id: nextId(), k: "", n: emptyOfKind(n.mapKind ?? dominantKind(n.entries)) }],
  });
  return (
    <div className="jv-map" role="group" aria-label={label}>
      {n.entries.length === 0 && <div className="muted small">No entries{n.omitEmpty ? " — nothing is stored until one is added" : ""}.</div>}
      {n.entries.map((e) => {
        const kind = kindOf(e.n);
        return (
          <div className="jv-map-row" key={e.id}>
            <input className="mono jv-map-key" value={e.k} aria-label={`${label} · key`} placeholder="key"
              aria-invalid={kerr.has(e.id) ? true : undefined} onChange={(ev) => set(e.id, { k: ev.target.value })} />
            {kind
              ? <Select className="jv-map-kind" value={kind} options={KIND_OPTIONS} autoSingle={false} ariaLabel={`${label} · ${e.k || "new entry"} · kind`}
                  onChange={(v) => set(e.id, { n: convertKind(e.n, v as ValueKind) })} />
              : <span />}
            <div className="jv-map-val">
              <NodeControl n={e.n} label={`${label} · ${e.k || "new entry"}`} depth={2} cell
                onChange={(nn) => set(e.id, { n: nn })} />
            </div>
            <Button kind="subtle" size="sm" ariaLabel={`Remove ${e.k || "entry"}`} title="Remove entry" onClick={() => remove(e.id)}>✕</Button>
            {kerr.has(e.id) && <span className="jv-err jv-map-err">{kerr.get(e.id)}</span>}
          </div>
        );
      })}
      <div><Button kind="subtle" size="sm" onClick={add}>+ Add entry</Button></div>
    </div>
  );
}

/* ----------------------------------------------------------------------------------- table */

/** A list of objects as an editable table: one column per key, add / remove / reorder rows. */
function TableEditor({ n, onChange, label }: { n: Extract<JNode, { t: "table" }>; onChange: (n: JNode) => void; label: string }) {
  const setCell = (rowId: number, col: string, nn: JNode) => onChange({
    ...n,
    rows: n.rows.map((r) => {
      if (r.id !== rowId) return r;
      const has = r.entries.some((e) => e.k === col);
      return {
        ...r,
        entries: has ? r.entries.map((e) => (e.k === col ? { ...e, n: nn } : e)) : [...r.entries, { id: nextId(), k: col, n: nn }],
      };
    }),
  });
  const addRow = () => onChange({ ...n, rows: [...n.rows, { id: nextId(), entries: [] }] });
  const removeRow = (id: number) => onChange({ ...n, rows: n.rows.filter((r) => r.id !== id) });
  const move = (i: number, d: -1 | 1) => {
    const j = i + d;
    if (j < 0 || j >= n.rows.length) return;
    const rows = n.rows.slice();
    [rows[i], rows[j]] = [rows[j], rows[i]];
    onChange({ ...n, rows });
  };
  return (
    <div className="jv-table-block">
      {n.rows.length === 0
        ? <div className="muted small">No rows{n.omitEmpty ? " — nothing is stored until one is added" : ""}.</div>
        : (
          <TableScroll>
            {/* ui-contract: allow raw-table — the inferred editor's list-of-objects grid: editable cells whose columns come from the data, inside TableScroll */}
            <table className="jv-table" aria-label={label}>
              <thead>
                <tr>
                  <th scope="col">#</th>
                  {n.cols.map((c) => <th key={c} scope="col" title={c}>{humanizeKey(c)}</th>)}
                  {/* no .sr-only here: an absolutely positioned label escapes TableScroll and widens the page */}
                  <th scope="col" aria-label="Row actions" />
                </tr>
              </thead>
              <tbody>
                {n.rows.map((r, i) => (
                  <tr key={r.id}>
                    <td className="mono">{i + 1}</td>
                    {n.cols.map((c) => {
                      const cellNode = r.entries.find((e) => e.k === c)?.n ?? n.protos[c] ?? emptyOfKind("str");
                      return (
                        <td key={c}>
                          <NodeControl n={cellNode} label={`${label} · row ${i + 1} · ${humanizeKey(c)}`} depth={3} cell
                            onChange={(nn) => setCell(r.id, c, nn)} />
                        </td>
                      );
                    })}
                    <td className="jv-row-ctrls">
                      <Button kind="subtle" size="sm" ariaLabel={`Move row ${i + 1} up`} title="Move up" disabled={i === 0} onClick={() => move(i, -1)}>↑</Button>
                      <Button kind="subtle" size="sm" ariaLabel={`Move row ${i + 1} down`} title="Move down" disabled={i === n.rows.length - 1} onClick={() => move(i, 1)}>↓</Button>
                      <Button kind="danger" size="sm" ariaLabel={`Remove row ${i + 1}`} title="Remove row" onClick={() => removeRow(r.id)}>✕</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        )}
      <div className="mt-4"><Button kind="subtle" size="sm" onClick={addRow}>+ Add row</Button></div>
    </div>
  );
}

/* ---------------------------------------------------------------------------- fields / node */

/** One node's control. A non-flat object outside a table cell is a fieldset of its own fields. */
function NodeControl({ n, onChange, label, depth, cell }: {
  n: JNode; onChange: (n: JNode) => void; label: string; depth: number; cell?: boolean;
}) {
  switch (n.t) {
    case "str": return <TextControl n={n} onChange={onChange} label={label} />;
    case "num": return <NumberControl n={n} onChange={onChange} label={label} />;
    case "bool": return <BoolControl n={n} onChange={onChange} label={label} />;
    case "list": return <ChipsEditor n={n} onChange={onChange} label={label} />;
    case "obj":
      if (n.flat && (depth > 0 || cell)) return <MapEditor n={n} onChange={onChange} label={label} />;
      return <FieldsBlock n={n} onChange={onChange} depth={depth} label={label} />;
    case "table": return <TableEditor n={n} onChange={onChange} label={label} />;
    case "fixed": return <FixedView v={n.v} />;
  }
}

const isBlock = (n: JNode) => n.t === "obj" || n.t === "table" || n.t === "fixed" || n.t === "list"
  || (n.t === "str" && (n.raw.length > 80 || n.raw.includes("\n")));

/** A record's (or a nested object's) fields, each labelled with its humanised key. At the root, a
 *  person may add a field; a field added here can be removed again. */
function FieldsBlock({ n, onChange, depth, label }: {
  n: Extract<JNode, { t: "obj" }>; onChange: (n: JNode) => void; depth: number; label?: string;
}) {
  const [added, setAdded] = useState<Set<number>>(() => new Set());
  const [newKey, setNewKey] = useState("");
  const [newKind, setNewKind] = useState<ValueKind>("str");
  const set = (id: number, nn: JNode) => onChange({ ...n, entries: n.entries.map((e) => (e.id === id ? { ...e, n: nn } : e)) });
  const taken = new Set(n.entries.map((e) => e.k));
  const keyClash = newKey.trim() !== "" && taken.has(newKey.trim());
  const addField = () => {
    const k = newKey.trim();
    if (!k || taken.has(k)) return;
    const id = nextId();
    const node: JNode = newKind === "str" ? { t: "str", raw: "" } : newKind === "bool" ? { t: "bool", v: false } : emptyOfKind(newKind);
    onChange({ ...n, entries: [...n.entries, { id, k, n: node }] });
    setAdded((s) => new Set(s).add(id));
    setNewKey("");
  };
  const body = (
    <div className="jv-fields">
      {n.entries.length === 0 && <div className="muted small jv-wide">No fields yet{depth === 0 ? " — add one below." : "."}</div>}
      {n.entries.map((e) => {
        const name = humanizeKey(e.k) || e.k;
        const where = label ? `${label} · ${name}` : name;
        const removable = added.has(e.id);
        const ctrl = <NodeControl n={e.n} depth={depth + 1} label={where} onChange={(nn) => set(e.id, nn)} />;
        if (e.n.t === "obj" && !e.n.flat) {
          return (
            <fieldset key={e.id} className="jv-fieldset jv-wide">
              <legend title={e.k}>{name}</legend>
              {ctrl}
            </fieldset>
          );
        }
        return (
          <div key={e.id} className={`jv-field${isBlock(e.n) ? " jv-wide" : ""}`}>
            <div className="jv-label" title={e.k}>
              <span>{name}</span>
              {removable && (
                <Button kind="subtle" size="sm" ariaLabel={`Remove ${name}`} title="Remove this field"
                  onClick={() => onChange({ ...n, entries: n.entries.filter((x) => x.id !== e.id) })}>✕</Button>
              )}
            </div>
            {ctrl}
          </div>
        );
      })}
    </div>
  );
  if (depth > 0) return body;
  return (
    <div>
      {body}
      <div className="jv-add-field">
        <span className="muted small">Add a field:</span>
        <input className="mono" value={newKey} placeholder="field key" aria-label="New field key"
          aria-invalid={keyClash ? true : undefined} onChange={(e) => setNewKey(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addField(); } }} />
        <Select value={newKind} options={KIND_OPTIONS} autoSingle={false} ariaLabel="New field kind"
          onChange={(v) => setNewKind(v as ValueKind)} />
        <Button kind="subtle" size="sm" disabled={!newKey.trim() || keyClash} onClick={addField}>+ Add field</Button>
        {keyClash && <span className="jv-err">That field already exists</span>}
      </div>
    </div>
  );
}

/* ----------------------------------------------------------------------------- public pieces */

/**
 * The form for a payload with no curated schema. `shape` is merged from sibling records
 * (shapeOf(activeRecords.map(r => r.payload))); `resetKey` re-reads `initial`. Reports
 * (payload, errors) on every change — a payload no one edited is reported byte-equivalent.
 */
export function InferredForm({ initial, shape, resetKey, onChange }: {
  initial: unknown; shape?: unknown; resetKey?: unknown;
  onChange: (payload: any, errors: Record<string, string>) => void;
}) {
  const [root, setRoot] = useState<JNode>(() => rootNodeFor(initial, shape));
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    setRoot(rootNodeFor(initial, shape));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);
  const out = useMemo(() => decodeRoot(root), [root]);
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  useEffect(() => { onChangeRef.current(out.value ?? {}, out.errors); }, [out]);
  const fixed = countFixed(root);
  const errs = Object.entries(out.errors);
  return (
    <div className="jv-form">
      {root.t === "obj"
        ? <FieldsBlock n={root} depth={0} onChange={setRoot} />
        : <FixedView v={root.t === "fixed" ? root.v : undefined} />}
      {fixed > 0 && (
        <div className="muted small mt-8">
          {fixed} value{fixed === 1 ? "" : "s"} the form cannot edit {fixed === 1 ? "is" : "are"} kept exactly as stored
          — change {fixed === 1 ? "it" : "them"} on the {ADVANCED} tab.
        </div>
      )}
      {errs.length > 0 && (
        <ul className="jv-errlist" aria-live="polite">
          {errs.slice(0, 6).map(([p, m]) => <li key={p} className="jv-err">{p}: {m}</li>)}
          {errs.length > 6 && <li className="jv-err">…and {errs.length - 6} more</li>}
        </ul>
      )}
    </div>
  );
}

/** One structured field inside SchemaForm (a map, a table, a chip list) over an editing node. */
export function JsonValueField({ node, onChange, label }: { node: JNode; onChange: (n: JNode) => void; label: string }) {
  if (!node || typeof node !== "object" || !("t" in node)) return <FixedView v={node} />;
  return <NodeControl n={node} onChange={onChange} label={label} depth={1} />;
}

/**
 * The raw-JSON textarea of an admin editor — ONLY ever behind an explicit, non-default
 * "Advanced · raw JSON" tab (contract §8A.3); its container carries data-raw-json-editor. Reports the
 * parsed payload, or the last good one with `{_raw: "Invalid JSON"}` while the text does not parse.
 */
export function RawJsonEditor({ initial, resetKey, onChange, label = "Payload (JSON)", rows = 12, editorId = "payload" }: {
  initial: unknown; resetKey?: unknown; onChange: (payload: any, errors: Record<string, string>) => void;
  label?: string; rows?: number; editorId?: string;
}) {
  const [rawText, setRawText] = useState<string>(() => JSON.stringify(initial ?? {}, null, 2));
  const [rawError, setRawError] = useState("");
  const lastGood = useRef<unknown>(initial ?? {});
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    lastGood.current = initial ?? {};
    setRawText(JSON.stringify(initial ?? {}, null, 2));
    setRawError("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);
  return (
    <div data-raw-json-editor={editorId}>
      <Field label={label} error={rawError || undefined}>
        <textarea rows={rows} className="mono small" value={rawText} spellCheck={false}
          onChange={(e) => {
            setRawText(e.target.value);
            try {
              const p = JSON.parse(e.target.value);
              lastGood.current = p;
              setRawError("");
              onChangeRef.current(p, {});
            } catch (err: any) {
              setRawError("Invalid JSON: " + err.message);
              onChangeRef.current(lastGood.current, { _raw: "Invalid JSON" });
            }
          }} />
      </Field>
    </div>
  );
}

/** The tab label every Form ↔ raw editor uses for its non-default raw tab. */
export const ADVANCED_RAW_TAB = ADVANCED;
