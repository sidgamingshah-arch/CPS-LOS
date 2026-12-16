/**
 * The editing model behind the inferred payload form (contract §8A — an editor opens in a FORM, never
 * raw JSON). Pure data, no React: a JSON value is ENCODED into a tree of typed editing nodes, the form
 * edits that tree immutably, and DECODE turns it back into the JSON value.
 *
 * Round-trip: decode(encode(v)) is byte-equivalent to v — every object keeps its key order, a number
 * is held as String(n) (which JavaScript turns back into exactly n), a string stays a string, a null
 * stays a null and anything the form cannot edit safely is carried verbatim as a `fixed` node. Only the
 * fields a person actually edits change.
 *
 * Inference (value, plus a SHAPE merged from sibling records): scalars → typed inputs; arrays of
 * strings or of numbers → a chip list; flat objects → a key-value map; nested objects → fieldsets;
 * arrays of objects → an editable table whose columns are the union of the rows' keys. Mixed arrays,
 * arrays of arrays, a list of objects inside a table cell and a null of unknown type are `fixed`.
 */

export type JNode =
  /** Text. `nullIfEmpty`: stored as null when left empty (the field was null). `omitEmpty`: left out when empty. */
  | { t: "str"; raw: string; nullIfEmpty?: boolean; omitEmpty?: boolean }
  /** A number held as the text typed; empty → left out (or null when the field was null). */
  | { t: "num"; raw: string; nullIfEmpty?: boolean }
  /** Yes / No. `unset`: not stored until a person ticks or unticks it. */
  | { t: "bool"; v: boolean; unset?: boolean }
  /** A list of strings or of numbers (chips). */
  | { t: "list"; of: "str" | "num"; items: string[]; omitEmpty?: boolean }
  /** An object. `flat` (every value a scalar or a scalar list) renders as a key-value map. */
  | { t: "obj"; entries: JEntry[]; flat: boolean; omitEmpty?: boolean; mapKind?: ValueKind }
  /** A list of objects: rows of entries; `cols` the union of keys, `protos` an empty node per column. */
  | { t: "table"; cols: string[]; protos: Record<string, JNode>; rows: JRow[]; omitEmpty?: boolean }
  /** Carried verbatim — the form shows it read-only and points to the Advanced · raw JSON tab. */
  | { t: "fixed"; v: unknown };

export type JEntry = { id: number; k: string; n: JNode };
export type JRow = { id: number; entries: JEntry[] };
export type ValueKind = "str" | "num" | "bool" | "list";
export type JError = { path: string; message: string };

let seq = 0;
export const nextId = () => ++seq;

const isPlain = (v: unknown): v is Record<string, unknown> => v != null && typeof v === "object" && !Array.isArray(v);
const isFiniteNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/* ------------------------------------------------------------------------------------ shape */

/** Merge two sample values into one shape: objects take the union of keys (first seen first), a list
 *  of objects collapses to ONE merged representative item, scalars keep the first non-null sample. */
export function mergeShape(a: unknown, b: unknown): unknown {
  if (a === undefined || a === null) return b === undefined ? a : normalizeShape(b);
  if (b === undefined || b === null) return normalizeShape(a);
  if (isPlain(a) && isPlain(b)) {
    const out: Record<string, unknown> = {};
    for (const k of Object.keys(a)) out[k] = mergeShape(a[k], b[k]);
    for (const k of Object.keys(b)) if (!(k in out)) out[k] = normalizeShape(b[k]);
    return out;
  }
  if (Array.isArray(a) && Array.isArray(b)) {
    const all = [...a, ...b];
    if (all.length && all.every(isPlain)) return [all.reduce<unknown>((s, x) => mergeShape(s, x), undefined)];
    return a.length ? normalizeShape(a) : normalizeShape(b);
  }
  return normalizeShape(a);
}

function normalizeShape(v: unknown): unknown {
  if (Array.isArray(v)) {
    if (v.length && v.every(isPlain)) return [v.reduce<unknown>((s, x) => mergeShape(s, x), undefined)];
    return v;
  }
  if (isPlain(v)) {
    const out: Record<string, unknown> = {};
    for (const k of Object.keys(v)) out[k] = normalizeShape(v[k]);
    return out;
  }
  return v;
}

/** One shape from many payloads (the active records of a master type, a pack's active payload). */
export function shapeOf(samples: unknown[]): unknown {
  return samples.reduce<unknown>((s, x) => mergeShape(s, x), undefined);
}

/* ----------------------------------------------------------------------------------- encode */

const scalarKind = (v: unknown): ValueKind | null =>
  typeof v === "string" ? "str" : isFiniteNum(v) ? "num" : typeof v === "boolean" ? "bool" : null;

function listOf(items: unknown[]): "str" | "num" | null {
  if (items.every((x) => typeof x === "string")) return "str";
  if (items.every(isFiniteNum)) return "num";
  return null;
}

/** An empty node of a value kind (a map's new entry, a table's new cell). */
export function emptyOfKind(kind: ValueKind): JNode {
  switch (kind) {
    case "num": return { t: "num", raw: "" };
    case "bool": return { t: "bool", v: false, unset: true };
    case "list": return { t: "list", of: "str", items: [], omitEmpty: true };
    default: return { t: "str", raw: "", omitEmpty: true };
  }
}

function isFlat(entries: JEntry[]): boolean {
  return entries.every((e) => e.n.t === "str" || e.n.t === "num" || e.n.t === "bool" || e.n.t === "list"
    || (e.n.t === "fixed" && (e.n.v == null || typeof e.n.v !== "object")));
}

/** The dominant value kind of a map's entries — the kind a newly added entry starts as. */
export function dominantKind(entries: JEntry[], fallback: ValueKind = "str"): ValueKind {
  const counts = new Map<ValueKind, number>();
  for (const e of entries) {
    const k: ValueKind | null = e.n.t === "str" || e.n.t === "num" || e.n.t === "bool" || e.n.t === "list" ? e.n.t : null;
    if (k) counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  let best: ValueKind = fallback, n = 0;
  for (const [k, c] of counts) if (c > n) { best = k; n = c; }
  return best;
}

/**
 * A value → its editing node. `shape` (merged from sibling records) fills in what the value alone
 * cannot say: the column set of an empty list of objects, the item kind of an empty list, the type of
 * a null. At the payload ROOT the shape's keys a record lacks are added as EMPTY entries (stored only if
 * filled) — never on a nested object, which may be a map whose keys are data.
 */
export function encode(v: unknown, shape?: unknown, depth = 0, cell = false): JNode {
  if (v === undefined) return template(shape, depth, cell);
  if (v === null) {
    const k = scalarKind(shape);
    if (k === "str") return { t: "str", raw: "", nullIfEmpty: true };
    if (k === "num") return { t: "num", raw: "", nullIfEmpty: true };
    return { t: "fixed", v: null };
  }
  if (typeof v === "string") return { t: "str", raw: v };
  if (isFiniteNum(v)) return { t: "num", raw: String(v) };
  if (typeof v === "boolean") return { t: "bool", v };
  if (Array.isArray(v)) {
    const itemShape = Array.isArray(shape) ? shape[0] : undefined;
    if (v.length === 0) {
      if (isPlain(itemShape) && !cell) return table([], itemShape, depth);
      const sk = scalarKind(itemShape);
      if (sk === "str" || sk === "num") return { t: "list", of: sk, items: [] };
      return { t: "fixed", v };
    }
    const of = listOf(v);
    if (of) return { t: "list", of, items: v.map((x) => String(x)) };
    if (v.every(isPlain) && !cell) return table(v as Record<string, unknown>[], itemShape, depth);
    return { t: "fixed", v };
  }
  if (isPlain(v)) {
    const sh = isPlain(shape) ? shape : undefined;
    const entries: JEntry[] = Object.keys(v).map((k) => ({ id: nextId(), k, n: encode(v[k], sh?.[k], depth + 1, cell) }));
    const flat = isFlat(entries);
    if (cell && !flat) return { t: "fixed", v };
    // The RECORD (the payload root) gains the fields its sibling records carry, as empty entries. A nested
    // object may be a map whose keys are data (facility types, question keys), so it never does.
    if (sh && depth === 0) {
      for (const k of Object.keys(sh)) {
        if (k in v) continue;
        const n = template(sh[k], depth + 1, cell);
        if (n.t !== "fixed") entries.push({ id: nextId(), k, n });
      }
    }
    return { t: "obj", entries, flat: isFlat(entries), mapKind: dominantKind(entries) };
  }
  return { t: "fixed", v };
}

function table(rows: Record<string, unknown>[], itemShape: unknown, depth: number): JNode {
  const cols: string[] = [];
  for (const r of rows) for (const k of Object.keys(r)) if (!cols.includes(k)) cols.push(k);
  if (isPlain(itemShape)) for (const k of Object.keys(itemShape)) if (!cols.includes(k)) cols.push(k);
  const sample: Record<string, unknown> = {};
  for (const c of cols) {
    const fromRows = rows.find((r) => r[c] !== undefined && r[c] !== null)?.[c];
    sample[c] = fromRows !== undefined ? fromRows : isPlain(itemShape) ? itemShape[c] : undefined;
  }
  const protos: Record<string, JNode> = {};
  for (const c of cols) protos[c] = template(sample[c], depth + 2, true);
  return {
    t: "table", cols, protos,
    rows: rows.map((r) => ({
      id: nextId(),
      entries: Object.keys(r).map((k) => ({ id: nextId(), k, n: encode(r[k], sample[k], depth + 2, true) })),
    })),
  };
}

/** An EMPTY node shaped like a sample (a new record, a field a sibling record carries, a new row's cell). */
export function template(shape: unknown, depth = 0, cell = false): JNode {
  if (typeof shape === "string") return { t: "str", raw: "", omitEmpty: true };
  if (isFiniteNum(shape)) return { t: "num", raw: "" };
  if (typeof shape === "boolean") return { t: "bool", v: false, unset: true };
  if (Array.isArray(shape)) {
    const item = shape[0];
    if (isPlain(item) && !cell) return { ...(table([], item, depth) as Extract<JNode, { t: "table" }>), omitEmpty: true };
    const sk = scalarKind(item);
    if (sk === "str" || sk === "num") return { t: "list", of: sk, items: [], omitEmpty: true };
    return { t: "fixed", v: undefined };
  }
  if (isPlain(shape)) {
    const entries: JEntry[] = [];
    for (const k of Object.keys(shape)) {
      const n = template(shape[k], depth + 1, cell);
      if (n.t !== "fixed") entries.push({ id: nextId(), k, n });
    }
    const flat = isFlat(entries);
    if (cell && !flat) return { t: "fixed", v: undefined };
    // A new table cell's map starts with no entries (a map's keys are data, not another row's); it is
    // stored only once a person adds one. A record / fieldset template keeps its field names.
    if (cell) return { t: "obj", entries: [], flat: true, omitEmpty: true, mapKind: dominantKind(entries) };
    return { t: "obj", entries, flat, omitEmpty: true, mapKind: dominantKind(entries) };
  }
  return { t: "fixed", v: undefined };
}

/* ----------------------------------------------------------------------------------- decode */

export type Decoded = { present: boolean; value?: unknown };

/** The local problem with one leaf (shown beside its control), or null. */
export function leafError(n: JNode): string | null {
  if (n.t === "num") {
    const s = n.raw.trim();
    if (s && !Number.isFinite(Number(s))) return "Enter a number";
  }
  if (n.t === "list" && n.of === "num") {
    const bad = n.items.find((x) => !Number.isFinite(Number(x.trim())) || !x.trim());
    if (bad !== undefined) return `“${bad}” is not a number`;
  }
  return null;
}

/** The key problems of a map / row, by entry id. */
export function keyErrors(entries: JEntry[]): Map<number, string> {
  const out = new Map<number, string>();
  const seen = new Map<string, number>();
  for (const e of entries) {
    const k = e.k.trim();
    if (!k) { if (decode(e.n, [], "").present) out.set(e.id, "A key is required"); continue; }
    if (seen.has(k)) out.set(e.id, `“${k}” is used twice`);
    else seen.set(k, e.id);
  }
  return out;
}

/** A node → its JSON value. Problems are appended to `errors` with a humanised path label. */
export function decode(n: JNode, errors: JError[], path: string): Decoded {
  switch (n.t) {
    case "str":
      if (n.raw === "") return n.nullIfEmpty ? { present: true, value: null } : n.omitEmpty ? { present: false } : { present: true, value: "" };
      return { present: true, value: n.raw };
    case "num": {
      const s = n.raw.trim();
      if (!s) return n.nullIfEmpty ? { present: true, value: null } : { present: false };
      const x = Number(s);
      if (!Number.isFinite(x)) { errors.push({ path, message: "enter a number" }); return { present: false }; }
      return { present: true, value: x };
    }
    case "bool":
      return n.unset ? { present: false } : { present: true, value: n.v };
    case "list": {
      if (n.items.length === 0 && n.omitEmpty) return { present: false };
      if (n.of === "num") {
        const e = leafError(n);
        if (e) errors.push({ path, message: e });
        return { present: true, value: n.items.map((x) => Number(x.trim())) };
      }
      return { present: true, value: n.items.slice() };
    }
    case "obj": {
      const out: Record<string, unknown> = {};
      const kerr = keyErrors(n.entries);
      for (const e of n.entries) {
        const p = path ? `${path} · ${e.k || "(no key)"}` : e.k || "(no key)";
        const ke = kerr.get(e.id);
        if (ke) { errors.push({ path: p, message: ke }); continue; }
        const d = decode(e.n, errors, p);
        if (d.present && e.k.trim()) out[e.k] = d.value;
      }
      if (n.omitEmpty && Object.keys(out).length === 0) return { present: false };
      return { present: true, value: out };
    }
    case "table": {
      if (n.rows.length === 0 && n.omitEmpty) return { present: false };
      return {
        present: true,
        value: n.rows.map((r, i) => {
          const o: Record<string, unknown> = {};
          for (const e of r.entries) {
            const d = decode(e.n, errors, `${path} · row ${i + 1} · ${e.k}`);
            if (d.present) o[e.k] = d.value;
          }
          return o;
        }),
      };
    }
    case "fixed":
      return n.v === undefined ? { present: false } : { present: true, value: n.v };
  }
}

/** The whole payload: decoded value + every problem, keyed by path for the editor's error map. */
export function decodeRoot(n: JNode): { value: unknown; errors: Record<string, string> } {
  const errs: JError[] = [];
  const d = decode(n, errs, "");
  const errors: Record<string, string> = {};
  for (const e of errs) errors[e.path || "payload"] = e.message;
  return { value: d.present ? d.value : (n.t === "obj" ? {} : undefined), errors };
}

/* ----------------------------------------------------------------------------------- edit ops */

/** Convert a map entry's node to another value kind, carrying the typed text across where it can. */
export function convertKind(n: JNode, kind: ValueKind): JNode {
  const text = n.t === "str" || n.t === "num" ? n.raw : n.t === "bool" ? (n.unset ? "" : String(n.v))
    : n.t === "list" ? n.items.join(", ") : "";
  switch (kind) {
    case "str": return { t: "str", raw: text };
    case "num": return { t: "num", raw: text };
    case "bool": return { t: "bool", v: text === "true" };
    case "list": return { t: "list", of: n.t === "num" ? "num" : "str", items: text ? [text] : [] };
  }
}

export const kindOf = (n: JNode): ValueKind | null =>
  n.t === "str" || n.t === "num" || n.t === "bool" || n.t === "list" ? n.t : null;

/** The editable fields a node would hand the form (for the "N fields kept read-only" pointer). */
export function countFixed(n: JNode): number {
  if (n.t === "fixed") return n.v === undefined ? 0 : 1;
  if (n.t === "obj") return n.entries.reduce((a, e) => a + countFixed(e.n), 0);
  if (n.t === "table") return n.rows.reduce((a, r) => a + r.entries.reduce((b, e) => b + countFixed(e.n), 0), 0);
  return 0;
}
