import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useCodes } from "./code-values";

export function Card({ title, sub, right, children, id }: {
  title?: string; sub?: string; right?: React.ReactNode; children: React.ReactNode;
  /** Optional DOM id — lets dashboard KPI tiles scroll to a specific card. */
  id?: string;
}) {
  return (
    <div className="card" id={id}>
      {(title || right) && (
        <div className="flexbetween">
          <div>{title && <h3>{title}</h3>}{sub && <div className="sub">{sub}</div>}</div>
          {right}
        </div>
      )}
      {children}
    </div>
  );
}

export function Stat({ label, value, delta, tone, onClick, title }: {
  label: string; value: React.ReactNode; delta?: string; tone?: string;
  /** When set, the whole tile becomes a keyboard-accessible drill-down control. */
  onClick?: () => void; title?: string;
}) {
  const clickable = !!onClick;
  return (
    <div
      className={`card stat${clickable ? " stat-click" : ""}`}
      title={title}
      role={clickable ? "button" : undefined}
      tabIndex={clickable ? 0 : undefined}
      onClick={onClick}
      onKeyDown={clickable ? (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); }
      } : undefined}
    >
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {delta && <div className="delta" style={{ color: tone }}>{delta}</div>}
    </div>
  );
}

export function Badge({ kind = "", children }: { kind?: string; children: React.ReactNode }) {
  return <span className={`badge ${kind}`}>{children}</span>;
}

const GRADE_TONE: Record<string, string> = {
  AAA: "ok", AA: "ok", A: "ok", BBB: "ok", BB: "warn", B: "warn", CCC: "bad", CC: "bad", C: "bad", D: "bad",
};
export function GradeBadge({ grade }: { grade?: string }) {
  if (!grade) return <span className="muted">—</span>;
  return <span className={`badge grade ${GRADE_TONE[grade] || ""}`}>{grade}</span>;
}

export function statusTone(status?: string): string {
  if (!status) return "";
  const s = status.toUpperCase();
  if (["VERIFIED", "APPROVED", "DECIDED", "STANDARD", "STAGE_1", "OK", "STRONG"].includes(s)) return "ok";
  if (["DECLINED", "REJECTED", "STAGE_3", "SEVERE", "LOSS", "EXIT"].includes(s)) return "bad";
  if (["PENDING_APPROVAL", "RE_KYC_DUE", "STAGE_2", "HIGH", "ESCALATED", "CONDITIONAL_APPROVE", "OPEN"].includes(s)) return "warn";
  return "info";
}

export function Button({ children, onClick, kind = "", disabled, busy, title }: {
  children: React.ReactNode; onClick?: () => void; kind?: string; disabled?: boolean;
  busy?: boolean;
  /**
   * Hover text. Worth having on the shared control rather than per-screen: a DISABLED button
   * explains nothing by itself, and the most common reason to disable one here is a governance
   * gate ("a named human must adopt or discard N recommendation(s) first") that the user can
   * act on once they know it.
   */
  title?: string;
}) {
  return (
    <button className={`btn ${kind}`} onClick={onClick} disabled={disabled || busy} title={title}>
      {busy ? "Working…" : children}
    </button>
  );
}

export function Field({ label, children, required, hint, error }: {
  label: string; children: React.ReactNode; required?: boolean; hint?: string; error?: string | null;
}) {
  // Stable, collision-free ids so the label / hint / error associate with the
  // control for assistive tech. Additive only — the visual output is unchanged.
  const rid = useId();
  const hintId = hint ? `${rid}-hint` : undefined;
  const errorId = error ? `${rid}-err` : undefined;
  const describedBy = error ? errorId : hintId;

  // If the control is a single element (input/select/textarea/etc.) we clone it to
  // inject an id + aria-invalid + aria-describedby, preserving any props it already
  // has. Fragments / multiple / non-element children fall back to the wrapping
  // label's implicit association (still accessible), with no htmlFor.
  let control = children;
  let forId: string | undefined;
  if (React.isValidElement(children) && children.type !== React.Fragment) {
    const cp = children.props as Record<string, unknown>;
    forId = (cp.id as string | undefined) ?? `${rid}-ctl`;
    const mergedDescribedBy =
      [cp["aria-describedby"] as string | undefined, describedBy].filter(Boolean).join(" ") || undefined;
    control = React.cloneElement(children as React.ReactElement<Record<string, unknown>>, {
      id: forId,
      "aria-invalid": error ? true : cp["aria-invalid"],
      "aria-describedby": mergedDescribedBy,
    });
  }

  return (
    <label className={`field${error ? " has-error" : ""}`} htmlFor={forId}>
      <span className="lbl">{label}{required && <span className="req" aria-hidden="true"> *</span>}</span>
      {control}
      {error
        ? <span className="field-error" id={errorId} role="alert">{error}</span>
        : hint && <span className="field-hint" id={hintId}>{hint}</span>}
    </label>
  );
}

/** A friendly placeholder for a screen (or card) that needs a selection/action first. */
export function EmptyState({ glyph = "◴", title, sub, action }: {
  glyph?: string; title: string; sub?: string; action?: React.ReactNode;
}) {
  return (
    <div className="empty">
      <div className="empty-glyph" aria-hidden="true">{glyph}</div>
      <div className="empty-title">{title}</div>
      {sub && <div className="empty-sub">{sub}</div>}
      {action && <div style={{ marginTop: 10 }}>{action}</div>}
    </div>
  );
}

/** Async data hook with a manual refresh trigger. */
export function useAsync<T>(fn: () => Promise<T>, deps: any[] = []): {
  data: T | null; error: string | null; loading: boolean; reload: () => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    fn().then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => { if (alive) setError(e.message); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, error, loading, reload };
}

export function Toast({ msg, onClose }: { msg: { text: string; err?: boolean } | null; onClose: () => void }) {
  useEffect(() => {
    if (msg) { const t = setTimeout(onClose, 4200); return () => clearTimeout(t); }
  }, [msg, onClose]);
  if (!msg) return null;
  return (
    <div
      className={`toast ${msg.err ? "err" : ""}`}
      role={msg.err ? "alert" : "status"}
      aria-live={msg.err ? "assertive" : "polite"}
    >
      {msg.text}
    </div>
  );
}

/* ---- Governance design language ----
   The product's spine: AI where it helps · Humans where regulation demands ·
   Deterministic figures throughout. These badges are used consistently wherever an
   action is AI-generated, human-gated, or a deterministic figure that AI never touches. */

export function AiBadge({ label = "AI · ADVISORY" }: { label?: string }) {
  return <span className="gov-badge ai" title="AI-generated · advisory · non-binding"><span className="gdot" aria-hidden="true" />{label}</span>;
}

export function HumanBadge({ label = "HUMAN-GATED" }: { label?: string }) {
  return <span className="gov-badge human" title="Requires a named accountable human"><span className="gdot" aria-hidden="true" />{label}</span>;
}

export function DeterministicBadge({ label = "DETERMINISTIC" }: { label?: string }) {
  return <span className="gov-badge det" title="Deterministic figure — AI never produces this"><span className="gdot" aria-hidden="true" />{label}</span>;
}

/** A small "● UNCHANGED / PRESERVED" tag for an authoritative figure an AI overlay left untouched. */
export function Unchanged({ label = "UNCHANGED" }: { label?: string }) {
  return <span className="unchanged"><span className="gdot" aria-hidden="true" />{label}</span>;
}

/**
 * Suggests → human-confirms flow indicator for suggest/confirm screens.
 *
 * `lane` names WHICH producer the left half is. It defaults to "ai", but a great many
 * suggest→confirm screens in this product are fed by a DETERMINISTIC engine — a parser, a
 * master-data catalogue, a template renderer — that calls no model on the shipped
 * `provider: none` default (several call none under ANY configuration, having no LlmClient
 * at all). Rendering those through the AI lane is the same false claim as an `audit.ai`
 * stamp on a run no model touched, only in the place an RM or an examiner actually reads;
 * note that AiBadge also carries the title "AI-generated · advisory · non-binding", so a
 * relabelled AiBadge would still assert AI to a screen reader and on hover. `lane="deterministic"`
 * renders the left half as a DeterministicBadge so the engine names itself. The HUMAN half is
 * unchanged in both lanes — the human gate is real either way.
 */
export function GovFlow({ ai, human, note, lane = "ai", modelDrafted, aiLabel, engineLabel }:
  {
    ai: string; human: string; note?: string; lane?: "ai" | "deterministic";
    /**
     * The run's OWN observation of whether a model drafted this object, when the API exposes it
     * (`llmDrafted`, `aiStatus`, `extractedBy`, …). Pass it on any TWO-BRANCH path and the lane
     * follows the object instead of a guess.
     *
     * Why this exists: hard-coding `lane="deterministic"` on a two-branch path trades over-claiming
     * for UNDER-claiming — a configured deployment then reads DETERMINISTIC over model-drafted
     * text, which hides a real model decision instead of inventing one. Both directions are the
     * same defect. `undefined` means the API tells us nothing, and the caller must then say which
     * lane it is asserting and why, in a comment, rather than picking one silently.
     */
    modelDrafted?: boolean | null;
    /** Left-lane text when a model DID draft it (defaults to `ai`). */
    aiLabel?: string;
    /** Left-lane text when it was deterministic (defaults to `ai`). */
    engineLabel?: string;
  }) {
  const resolved: "ai" | "deterministic" =
    modelDrafted === true ? "ai" : modelDrafted === false ? "deterministic" : lane;
  const label = resolved === "deterministic" ? (engineLabel ?? ai) : (aiLabel ?? ai);
  return (
    <div className="gov-flow">
      {resolved === "deterministic" ? <DeterministicBadge label={label} /> : <AiBadge label={label} />}
      {" "}<span className="gov-flow-arrow" aria-hidden="true">→</span> <HumanBadge label={human} />
      {note && <span className="gov-flow-note">{note}</span>}
    </div>
  );
}

/**
 * A provenance chip that follows the object rather than the screen: AI when a model drafted it,
 * DETERMINISTIC when none did, and an explicitly UNKNOWN chip when the API exposes no flag — which
 * is the honest third state and the one a hard-coded badge silently removes.
 */
export function ProvenanceBadge({ modelDrafted, aiLabel = "AI · advisory", engineLabel = "DETERMINISTIC · advisory" }:
  { modelDrafted?: boolean | null; aiLabel?: string; engineLabel?: string }) {
  if (modelDrafted === true) return <AiBadge label={aiLabel} />;
  if (modelDrafted === false) return <DeterministicBadge label={engineLabel} />;
  return <span className="gov-badge" title="This response does not state whether a model drafted it">PROVENANCE NOT STATED</span>;
}

/** The three-part governance promise, rendered as a slim strip (used in the app shell). */
export function GovernanceStrip() {
  return (
    <div className="gov-strip">
      <span><b>AI</b> where it helps</span>
      <span className="gsep" />
      <span><b>Humans</b> where regulation demands</span>
      <span className="gsep" />
      <span><b>Deterministic figures</b> throughout</span>
    </div>
  );
}

/**
 * The signature governance frame: AI ADVISORY on the left, the AUTHORITATIVE figure
 * on the right marked UNCHANGED. One glance says "AI recommends, humans decide,
 * the figure of record is preserved."
 */
export function GovSplit({ advisoryLabel, advisory, authLabel, auth, modelDrafted }: {
  advisoryLabel: string; advisory: React.ReactNode; authLabel: string; auth: React.ReactNode;
  /**
   * The advisory object's OWN record of whether a model drafted it. Omitted (undefined) keeps the
   * original AI chip for existing callers; pass it on a two-branch path so the head follows the object.
   */
  modelDrafted?: boolean | null;
}) {
  return (
    <div className="gov-split">
      <div className="gov-pane ai">
        <div className="gov-pane-head">{modelDrafted === undefined ? <AiBadge /> : <ProvenanceBadge modelDrafted={modelDrafted} aiLabel="AI · ADVISORY" engineLabel="DETERMINISTIC · ADVISORY" />} <span>{advisoryLabel}</span></div>
        <div className="gov-pane-body">{advisory}</div>
      </div>
      <div className="gov-arrow" aria-hidden="true">→</div>
      <div className="gov-pane auth">
        <div className="gov-pane-head"><DeterministicBadge label="AUTHORITATIVE" /> <Unchanged /></div>
        <div className="gov-pane-body">
          <div className="gov-auth-label">{authLabel}</div>
          {auth}
        </div>
      </div>
    </div>
  );
}

/* ============================================================================
   DataTable — one reusable, dependency-free list surface. Client-side keyword
   search, per-column filters, single-column sort, a column chooser, pagination,
   CSV export and named saved views. Column-chooser hidden set, page size and
   saved views persist to localStorage under `helix.dt.<id>.*`. Every table in
   the app should adopt this instead of hand-rolling a <table>.
   ============================================================================ */

export type Col<T> = {
  key: string;
  header: string;
  /** Cell renderer; defaults to String(row[key]). */
  render?: (row: T) => React.ReactNode;
  /** Sort/filter/CSV basis; defaults to row[key]. */
  value?: (row: T) => string | number;
  /** Sortable header (default true). */
  sortable?: boolean;
  /** Included in keyword search + per-column filter (default true). */
  filterable?: boolean;
  /** Included in CSV export (default true). */
  csv?: boolean;
  width?: string;
  /** Cell/header alignment; "right" reuses the numeric (tabular) column style. */
  align?: "left" | "right" | "center";
  /**
   * Opt-in per-cell inline editing (CLoM F5). Only takes effect when the table is
   * also given an `onCellSave` handler; otherwise it is ignored and the cell renders
   * and behaves exactly as before. When ON, clicking the cell opens an inline editor
   * (Enter commits, Escape / blur cancel).
   */
  editable?: boolean;
};

export type DataTableProps<T> = {
  /** Stable id → localStorage key for the column chooser, page size + saved views. */
  id: string;
  columns: Col<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  initialPageSize?: number;
  empty?: React.ReactNode;
  /** Slot for page-specific actions, right of the toolbar. */
  toolbarRight?: React.ReactNode;
  /** Optional extra class(es) per row (e.g. to mark a selected row). Additive: when
   *  absent the row markup is byte-identical to before. */
  rowClassName?: (row: T) => string | undefined;
  /**
   * Inline-edit commit handler. When provided together with a column's `editable`
   * flag, editable cells become click-to-edit. Awaited on Enter: resolve to close
   * the editor, reject to surface the error inline and keep the editor open.
   */
  onCellSave?: (row: T, colKey: string, newValue: string) => Promise<void>;
  /**
   * Default sort applied on first mount (e.g. newest-first on a timestamp/id
   * column). It only SEEDS the initial state — the user can still re-sort any
   * column, and applying a saved view overrides it. The key may reference a
   * column OR a raw row field that isn't shown as a column (e.g. `id`).
   */
  initialSort?: { key: string; dir: "asc" | "desc" };
};

type DtSort = { key: string; dir: "asc" | "desc" } | null;
type DtView = {
  name: string;
  keyword: string;
  colFilters: Record<string, string>;
  sort: DtSort;
  hidden: string[];
  pageSize: number;
};

function dtLoad<V>(key: string, fallback: V): V {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as V) : fallback;
  } catch {
    return fallback;
  }
}
function dtStore(key: string, val: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch {
    /* localStorage unavailable — feature degrades to session-only */
  }
}

export function DataTable<T>({
  id, columns, rows, rowKey, onRowClick, initialPageSize = 25, empty, toolbarRight,
  rowClassName, onCellSave, initialSort,
}: DataTableProps<T>) {
  const colsKey = `helix.dt.${id}.cols`;
  const sizeKey = `helix.dt.${id}.size`;
  const viewsKey = `helix.dt.${id}.views`;

  const [keyword, setKeyword] = useState("");
  const [showFilters, setShowFilters] = useState(false);
  const [colFilters, setColFilters] = useState<Record<string, string>>({});
  // Seeded once from `initialSort`; the user's own sort / an applied saved view
  // then take over. Not persisted independently, so it never fights localStorage.
  const [sort, setSort] = useState<DtSort>(() => initialSort ?? null);
  const [hidden, setHidden] = useState<string[]>(() => dtLoad<string[]>(colsKey, []));
  const [pageSize, setPageSize] = useState<number>(() => dtLoad<number>(sizeKey, initialPageSize));
  const [page, setPage] = useState(0);
  const [views, setViews] = useState<DtView[]>(() => dtLoad<DtView[]>(viewsKey, []));
  const [menu, setMenu] = useState<null | "cols" | "views">(null);
  const [viewName, setViewName] = useState("");
  // Inline-edit state (inert unless a column is `editable` AND onCellSave is set).
  const [editing, setEditing] = useState<{ rowKey: string; colKey: string } | null>(null);
  const [editValue, setEditValue] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const toolbarRef = useRef<HTMLDivElement>(null);
  const colsBtnRef = useRef<HTMLButtonElement>(null);
  const viewsBtnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  // Guards against a double-submit (Enter pressed twice, or blur racing a commit).
  const savingRef = useRef(false);

  useEffect(() => { dtStore(colsKey, hidden); }, [colsKey, hidden]);
  useEffect(() => { dtStore(sizeKey, pageSize); }, [sizeKey, pageSize]);
  useEffect(() => { dtStore(viewsKey, views); }, [viewsKey, views]);

  const colFiltersKey = JSON.stringify(colFilters);
  // Any change to the filtered/sorted shape returns to the first page.
  useEffect(() => { setPage(0); }, [keyword, colFiltersKey, pageSize, sort]);

  // Close an open menu on an outside click.
  useEffect(() => {
    if (!menu) return;
    const onDown = (e: MouseEvent) => {
      if (toolbarRef.current && !toolbarRef.current.contains(e.target as Node)) setMenu(null);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [menu]);

  // Keyboard operability for the column-chooser / saved-views menus: move focus into
  // the menu on open, close on Escape and return focus to the trigger that opened it.
  useEffect(() => {
    if (!menu) return;
    menuRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        const trigger = menu === "cols" ? colsBtnRef.current : viewsBtnRef.current;
        setMenu(null);
        trigger?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menu]);

  const basis = useCallback((col: Col<T>, row: T): string | number => {
    if (col.value) return col.value(row);
    const v = (row as any)[col.key];
    if (v == null) return "";
    return typeof v === "number" ? v : String(v);
  }, []);
  const basisStr = useCallback((col: Col<T>, row: T) => String(basis(col, row)), [basis]);

  // ---- inline cell editing ----
  const startEdit = useCallback((row: T, col: Col<T>, rk: string) => {
    if (savingRef.current) return;
    // Re-clicking the cell already being edited must not wipe the in-progress draft.
    if (editing && editing.rowKey === rk && editing.colKey === col.key) return;
    setEditValue(basisStr(col, row));
    setEditError(null);
    setEditing({ rowKey: rk, colKey: col.key });
  }, [basisStr, editing]);

  const cancelEdit = useCallback(() => {
    if (savingRef.current) return; // never tear down mid-commit
    setEditing(null);
    setEditError(null);
  }, []);

  const commitEdit = useCallback(async (row: T, col: Col<T>) => {
    if (savingRef.current || !onCellSave) return; // in-flight guard
    savingRef.current = true;
    setEditBusy(true);
    setEditError(null);
    try {
      await onCellSave(row, col.key, editValue);
      savingRef.current = false;
      setEditBusy(false);
      setEditing(null); // success → close the editor
    } catch (e: any) {
      // Reject → keep the editor open and surface the reason inline.
      savingRef.current = false;
      setEditBusy(false);
      setEditError(e && e.message ? String(e.message) : "Save failed");
    }
  }, [onCellSave, editValue]);

  const visibleCols = columns.filter((c) => !hidden.includes(c.key));

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    const active = Object.entries(colFilters).filter(([, v]) => v.trim() !== "");
    if (!kw && active.length === 0) return rows;
    return rows.filter((row) => {
      if (kw) {
        const hit = columns.some((c) => c.filterable !== false && basisStr(c, row).toLowerCase().includes(kw));
        if (!hit) return false;
      }
      for (const [key, val] of active) {
        const col = columns.find((c) => c.key === key);
        if (col && !basisStr(col, row).toLowerCase().includes(val.trim().toLowerCase())) return false;
      }
      return true;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, columns, keyword, colFiltersKey, basisStr]);

  const sorted = useMemo(() => {
    if (!sort) return filtered;
    const sortKey = sort.key;
    const col = columns.find((c) => c.key === sortKey);
    // Fall back to the raw row field when the sort key has no matching column —
    // lets `initialSort` seed on an id/timestamp that isn't rendered as a column.
    const valueOf = col
      ? (row: T) => basis(col, row)
      : (row: T): string | number => {
          const v = (row as any)[sortKey];
          if (v == null) return "";
          return typeof v === "number" ? v : String(v);
        };
    const dir = sort.dir === "asc" ? 1 : -1;
    return [...filtered].sort((a, b) => {
      const av = valueOf(a), bv = valueOf(b);
      let cmp: number;
      if (typeof av === "number" && typeof bv === "number") cmp = av - bv;
      else cmp = String(av).localeCompare(String(bv), undefined, { numeric: true, sensitivity: "base" });
      return cmp * dir;
    });
  }, [filtered, sort, columns, basis]);

  const total = sorted.length;
  const eff = pageSize === 0 ? (total || 1) : pageSize;
  const pageCount = Math.max(1, Math.ceil(total / eff));
  const safePage = Math.min(page, pageCount - 1);
  const start = safePage * eff;
  const visible = sorted.slice(start, start + eff);

  const toggleSort = (col: Col<T>) => {
    if (col.sortable === false) return;
    setSort((s) => {
      if (!s || s.key !== col.key) return { key: col.key, dir: "asc" };
      if (s.dir === "asc") return { key: col.key, dir: "desc" };
      return null;
    });
  };

  const toggleColumn = (key: string) =>
    setHidden((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]));

  const exportCsv = () => {
    const cols = visibleCols.filter((c) => c.csv !== false);
    const esc = (s: string) => {
      // Neutralise CSV/spreadsheet formula injection: a value whose first character is
      // =,+,-,@,tab or CR is interpreted as a formula by Excel/Sheets. Prefix a single
      // quote so the cell is rendered as inert text, then apply quote/comma escaping.
      const guarded = /^[=+\-@\t\r]/.test(s) ? "'" + s : s;
      return /[",\n]/.test(guarded) ? '"' + guarded.replace(/"/g, '""') + '"' : guarded;
    };
    const lines = [cols.map((c) => esc(c.header)).join(",")];
    for (const row of sorted) lines.push(cols.map((c) => esc(basisStr(c, row))).join(","));
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const d = new Date();
    const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
    const a = document.createElement("a");
    a.href = url;
    a.download = `${id}-${stamp}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const saveView = () => {
    const name = viewName.trim();
    if (!name) return;
    const v: DtView = { name, keyword, colFilters, sort, hidden, pageSize };
    setViews((prev) => [...prev.filter((x) => x.name !== name), v]);
    setViewName("");
  };
  const applyView = (v: DtView) => {
    setKeyword(v.keyword || "");
    setColFilters(v.colFilters || {});
    setSort(v.sort ?? null);
    setHidden(v.hidden || []);
    setPageSize(v.pageSize ?? initialPageSize);
    setMenu(null);
  };
  const deleteView = (name: string) => setViews((prev) => prev.filter((x) => x.name !== name));

  const alignCls = (c: Col<T>) => (c.align === "right" ? "num" : c.align === "center" ? "dt-center" : "");

  return (
    <div className="dt">
      <div className="dt-toolbar" ref={toolbarRef}>
        <div className="dt-toolbar-left">
          <div className="dt-search">
            <span className="dt-search-ico" aria-hidden="true">⌕</span>
            <input
              className="dt-search-input" type="search" value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="Search…" aria-label="Search table"
            />
          </div>
          <button className={`btn subtle dt-btn${showFilters ? " active" : ""}`}
            aria-pressed={showFilters} onClick={() => setShowFilters((s) => !s)}>Filters</button>

          <div className="dt-menu-wrap">
            <button ref={colsBtnRef} className="btn subtle dt-btn" aria-haspopup="true" aria-expanded={menu === "cols"}
              onClick={() => setMenu(menu === "cols" ? null : "cols")}>Columns</button>
            {menu === "cols" && (
              <div className="dt-menu" role="menu" aria-label="Show columns" tabIndex={-1} ref={menuRef}>
                <div className="dt-menu-title">Show columns</div>
                {columns.map((c) => (
                  <label key={c.key} className="dt-menu-check">
                    <input type="checkbox" checked={!hidden.includes(c.key)}
                      onChange={() => toggleColumn(c.key)} aria-label={`Toggle column ${c.header || c.key}`} />
                    <span>{c.header || c.key}</span>
                  </label>
                ))}
              </div>
            )}
          </div>

          <div className="dt-menu-wrap">
            <button ref={viewsBtnRef} className="btn subtle dt-btn" aria-haspopup="true" aria-expanded={menu === "views"}
              onClick={() => setMenu(menu === "views" ? null : "views")}>Views</button>
            {menu === "views" && (
              <div className="dt-menu" role="menu" aria-label="Saved views" tabIndex={-1} ref={menuRef}>
                <div className="dt-menu-title">Saved views</div>
                {views.length === 0 && <div className="dt-menu-empty">No saved views yet.</div>}
                {views.map((v) => (
                  <div key={v.name} className="dt-view-row">
                    <button className="dt-view-apply" onClick={() => applyView(v)}>{v.name}</button>
                    <button className="dt-view-del" aria-label={`Delete view ${v.name}`}
                      onClick={() => deleteView(v.name)}>×</button>
                  </div>
                ))}
                <div className="dt-view-save">
                  <input value={viewName} onChange={(e) => setViewName(e.target.value)}
                    placeholder="Name this view" aria-label="New view name"
                    onKeyDown={(e) => { if (e.key === "Enter") saveView(); }} />
                  <button className="btn subtle dt-btn" disabled={!viewName.trim()} onClick={saveView}>Save</button>
                </div>
              </div>
            )}
          </div>

          <button className="btn subtle dt-btn" onClick={exportCsv}>Export CSV</button>
        </div>
        {toolbarRight && <div className="dt-toolbar-right">{toolbarRight}</div>}
      </div>

      {rows.length === 0 ? (
        <div className="dt-empty">{empty ?? <div className="muted">No rows.</div>}</div>
      ) : (
        <>
          <div className="dt-table-wrap">
            <table className="dt-table">
              <thead>
                <tr>
                  {visibleCols.map((c) => {
                    const sortable = c.sortable !== false;
                    const active = sort?.key === c.key;
                    const arrow = active ? (sort!.dir === "asc" ? "▲" : "▼") : "";
                    const ariaSort: React.AriaAttributes["aria-sort"] = !sortable
                      ? undefined
                      : active
                        ? (sort!.dir === "asc" ? "ascending" : "descending")
                        : "none";
                    return (
                      <th key={c.key} scope="col" aria-sort={ariaSort}
                        className={alignCls(c)} style={c.width ? { width: c.width } : undefined}>
                        {sortable ? (
                          <button className={`dt-sort${active ? " active" : ""}`}
                            onClick={() => toggleSort(c)} aria-label={`Sort by ${c.header}`}>
                            <span>{c.header}</span>
                            {arrow && <span className="dt-sort-arrow" aria-hidden="true">{arrow}</span>}
                          </button>
                        ) : <span>{c.header}</span>}
                      </th>
                    );
                  })}
                </tr>
                {showFilters && (
                  <tr className="dt-filter-row">
                    {visibleCols.map((c) => (
                      <th key={c.key} className={alignCls(c)}>
                        {c.filterable !== false && (
                          <input className="dt-filter-input" value={colFilters[c.key] || ""}
                            onChange={(e) => setColFilters((f) => ({ ...f, [c.key]: e.target.value }))}
                            placeholder="Filter" aria-label={`Filter ${c.header}`} />
                        )}
                      </th>
                    ))}
                  </tr>
                )}
              </thead>
              <tbody>
                {visible.map((row) => {
                  const k = rowKey(row);
                  const extraCls = rowClassName?.(row);
                  const trCls = [onRowClick ? "rowlink" : "", extraCls || ""].filter(Boolean).join(" ") || undefined;
                  return (
                    <tr key={k} className={trCls}
                      onClick={onRowClick ? () => onRowClick(row) : undefined}>
                      {visibleCols.map((c) => {
                        // Editing only engages when the column opts in AND the table has a save
                        // handler. Otherwise the cell is byte-identical to the original markup.
                        const cellEditable = !!(c.editable && onCellSave);
                        if (!cellEditable) {
                          return (
                            <td key={c.key} className={alignCls(c)}>
                              {c.render ? c.render(row) : String((row as any)[c.key] ?? "")}
                            </td>
                          );
                        }
                        const isEditingCell = editing?.rowKey === k && editing?.colKey === c.key;
                        return (
                          <td key={c.key} className={[alignCls(c), "dt-cell-edit"].filter(Boolean).join(" ")}
                            onClick={(e) => { e.stopPropagation(); if (!isEditingCell) startEdit(row, c, k); }}>
                            {isEditingCell ? (
                              <span className={`dt-edit${editBusy ? " busy" : ""}${editError ? " has-error" : ""}`}>
                                <input
                                  className="dt-edit-input" autoFocus value={editValue} readOnly={editBusy}
                                  aria-label={`Edit ${c.header || c.key}`} aria-invalid={editError ? true : undefined}
                                  onClick={(e) => e.stopPropagation()}
                                  onChange={(e) => setEditValue(e.target.value)}
                                  onKeyDown={(e) => {
                                    if ((e.nativeEvent as any).isComposing) return; // don't commit mid-IME
                                    if (e.key === "Enter") { e.preventDefault(); commitEdit(row, c); }
                                    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cancelEdit(); }
                                  }}
                                  onBlur={() => { if (!savingRef.current) cancelEdit(); }}
                                />
                                {editBusy && <span className="dt-edit-spin" aria-hidden="true" />}
                                {editError && <span className="dt-edit-err" role="alert">{editError}</span>}
                              </span>
                            ) : (
                              <span className="dt-edit-trigger" role="button" tabIndex={0}
                                aria-label={`Edit ${c.header || c.key}`} title="Click to edit"
                                onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); startEdit(row, c, k); } }}>
                                {c.render ? c.render(row) : String((row as any)[c.key] ?? "")}
                                <span className="dt-edit-pencil" aria-hidden="true">✎</span>
                              </span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
                {visible.length === 0 && (
                  <tr><td colSpan={Math.max(1, visibleCols.length)} className="muted dt-no-match">
                    No rows match the current filters.
                  </td></tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="dt-footer">
            <label className="dt-pagesize">
              <span>Rows</span>
              <select value={pageSize} onChange={(e) => setPageSize(Number(e.target.value))} aria-label="Rows per page">
                <option value={10}>10</option>
                <option value={25}>25</option>
                <option value={50}>50</option>
                <option value={100}>100</option>
                <option value={0}>All</option>
              </select>
            </label>
            <div className="dt-footer-right">
              <span className="dt-range">
                {total === 0 ? "0" : `${start + 1}–${Math.min(start + eff, total)}`} of {total}
              </span>
              <button className="btn subtle dt-btn" aria-label="Previous page"
                disabled={safePage <= 0} onClick={() => setPage(Math.max(0, safePage - 1))}>Prev</button>
              <button className="btn subtle dt-btn" aria-label="Next page"
                disabled={safePage >= pageCount - 1} onClick={() => setPage(Math.min(pageCount - 1, safePage + 1))}>Next</button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/* ============================================================================
   QuickCreate — a reusable "＋ Quick create" modal (gap #52). A compact,
   config-driven form rendered inside a focus-trapped, Escape-dismissable dialog.
   Each row reuses Field (hint / required / error slots) so inline validation and
   accessibility come for free. Adopted on list screens (Counterparties, Deals) as
   a fast create path that sits ALONGSIDE — never replaces — the full create forms.
   a11y: role="dialog" + aria-modal + aria-labelledby; focus moves in on open,
   is trapped while open, and is restored to the trigger on close.
   ============================================================================ */

export type QuickField = {
  name: string;
  label: string;
  /** Control type; defaults to "text". */
  type?: "text" | "number" | "select" | "textarea";
  required?: boolean;
  hint?: string;
  placeholder?: string;
  /** Options for a "select" field. */
  options?: { value: string; label: string }[];
};

export function QuickCreate({
  buttonLabel = "＋ Quick create",
  buttonKind = "ghost",
  title,
  sub,
  fields,
  submitLabel = "Create",
  onSubmit,
}: {
  buttonLabel?: React.ReactNode;
  buttonKind?: string;
  title: string;
  sub?: string;
  fields: QuickField[];
  submitLabel?: string;
  /** Resolve to close the modal; reject (Error) to keep it open and show the reason. */
  onSubmit: (values: Record<string, string>) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const seed = useCallback(() => {
    const init: Record<string, string> = {};
    for (const f of fields) init[f.name] = f.type === "select" ? (f.options?.[0]?.value ?? "") : "";
    setValues(init);
    setErrors({});
  }, [fields]);

  const openModal = () => { seed(); setBusy(false); setOpen(true); };
  const close = useCallback(() => {
    setOpen(false);
    setBusy(false);
    triggerRef.current?.focus();
  }, []);

  // Move focus in, trap Tab within the dialog, and close on Escape while open.
  useEffect(() => {
    if (!open) return;
    const dlg = dialogRef.current;
    const focusables = () =>
      Array.from(dlg?.querySelectorAll<HTMLElement>(
        'input, select, textarea, button, [href], [tabindex]:not([tabindex="-1"])',
      ) ?? []).filter((el) => !el.hasAttribute("disabled"));
    focusables()[0]?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (e.key === "Tab") {
        const els = focusables();
        if (els.length === 0) return;
        const first = els[0], last = els[els.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [open, close]);

  const validate = (): boolean => {
    const errs: Record<string, string> = {};
    for (const f of fields) {
      const v = (values[f.name] ?? "").trim();
      if (f.required && !v) errs[f.name] = `${f.label} is required`;
      else if (f.type === "number" && v && Number.isNaN(Number(v))) errs[f.name] = "Enter a valid number";
    }
    setErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const submit = async () => {
    if (busy) return;
    if (!validate()) return;
    setBusy(true);
    try {
      await onSubmit(values);
      close();
    } catch (e: any) {
      // Keep the modal open; surface the server / caller message against the form.
      setErrors((prev) => ({ ...prev, _form: e?.message ? String(e.message) : "Create failed" }));
      setBusy(false);
    }
  };

  const setVal = (name: string, v: string) => setValues((prev) => ({ ...prev, [name]: v }));

  return (
    <>
      <button ref={triggerRef} type="button" className={`btn ${buttonKind}`} onClick={openModal}>{buttonLabel}</button>
      {open && (
        <div className="qc-scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
          <div
            className="qc-modal" role="dialog" aria-modal="true" aria-labelledby={titleId}
            ref={dialogRef} onMouseDown={(e) => e.stopPropagation()}
          >
            <div className="qc-head">
              <div>
                <h3 id={titleId}>{title}</h3>
                {sub && <div className="sub">{sub}</div>}
              </div>
              <button className="qc-close" type="button" aria-label="Close" onClick={close}>×</button>
            </div>
            <div className="qc-body">
              {fields.map((f) => {
                const err = errors[f.name] || null;
                const shared = {
                  value: values[f.name] ?? "",
                  onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
                    setVal(f.name, e.target.value),
                  placeholder: f.placeholder,
                };
                return (
                  <Field key={f.name} label={f.label} required={f.required} hint={f.hint} error={err}>
                    {f.type === "select" ? (
                      <select {...shared}>
                        {(f.options ?? []).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                      </select>
                    ) : f.type === "textarea" ? (
                      <textarea rows={3} {...shared} />
                    ) : (
                      <input type={f.type === "number" ? "number" : "text"} {...shared} />
                    )}
                  </Field>
                );
              })}
              {errors._form && <div className="alert err" role="alert">{errors._form}</div>}
            </div>
            <div className="qc-foot">
              <Button kind="subtle" onClick={close}>Cancel</Button>
              <Button onClick={submit} busy={busy}>{submitLabel}</Button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

/* ============================================================================
   Modal — a reusable centered dialog (focus-trapped, Escape-dismissable). Reuses
   the QuickCreate chrome (.qc-scrim/.qc-modal/.qc-head/.qc-body/.qc-foot). Unlike
   QuickCreate it renders arbitrary children (used for the full New-counterparty
   form, which carries risk-flag checkboxes QuickCreate can't express) and is
   externally-controlled via onClose. `wide` widens it for richer forms.
   ============================================================================ */
export function Modal({ title, sub, onClose, wide, children, footer }: {
  title: React.ReactNode;
  sub?: React.ReactNode;
  onClose: () => void;
  wide?: boolean;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const dlg = dialogRef.current;
    const focusables = () =>
      Array.from(dlg?.querySelectorAll<HTMLElement>(
        'input, select, textarea, button, [href], [tabindex]:not([tabindex="-1"])',
      ) ?? []).filter((el) => !el.hasAttribute("disabled"));
    focusables()[0]?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); return; }
      if (e.key === "Tab") {
        const els = focusables();
        if (els.length === 0) return;
        const first = els[0], last = els[els.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  return (
    <div className="qc-scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`qc-modal${wide ? " wide" : ""}`} role="dialog" aria-modal="true" aria-labelledby={titleId}
        ref={dialogRef} onMouseDown={(e) => e.stopPropagation()}>
        <div className="qc-head">
          <div><h3 id={titleId}>{title}</h3>{sub && <div className="sub">{sub}</div>}</div>
          <button className="qc-close" type="button" aria-label="Close" onClick={onClose}>×</button>
        </div>
        <div className="qc-body">{children}</div>
        {footer && <div className="qc-foot">{footer}</div>}
      </div>
    </div>
  );
}

/* ============================================================================
   Tabs — a lightweight, a11y-correct tab strip (role=tablist/tab, aria-selected,
   roving tabIndex). Reuses the .chip-row/.chip-toggle pill idiom so no new visual
   language is introduced. Used to break a busy detail screen into workflow steps.
   ============================================================================ */
export function Tabs({ tabs, active, onChange }: {
  tabs: { key: string; label: React.ReactNode }[];
  active: string;
  onChange: (key: string) => void;
}) {
  return (
    <div className="chip-row tabs" role="tablist" aria-label="Sections">
      {tabs.map((t) => (
        <button
          key={t.key} type="button" role="tab" id={`tab-${t.key}`}
          aria-selected={active === t.key} aria-controls={`tabpanel-${t.key}`}
          tabIndex={active === t.key ? 0 : -1}
          className={`chip-toggle${active === t.key ? " on" : ""}`}
          onClick={() => onChange(t.key)}
        >{t.label}</button>
      ))}
    </div>
  );
}

/** Turn an enum/token like RATING_APPROVAL into "Rating approval" for display. */
export function humanize(s?: string | null): string {
  if (!s) return "";
  const t = String(s).replace(/[_-]+/g, " ").trim().toLowerCase();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "";
}

/** A small "SIMULATED" marker for stand-in / dummy-integration data (no live external call). */
export function SimChip({ label = "SIMULATED", title }: { label?: string; title?: string }) {
  return (
    <span className="sim-chip" title={title || "Simulated / demo data — no live external system is called. A real feed replaces this at deployment."}>
      ◑ {label}
    </span>
  );
}

/**
 * A compact info affordance — collapses a verbose on-screen blurb behind an ⓘ button that reveals
 * the full text on HOVER or CLICK (click pins it open; Escape / outside-click / re-click closes).
 * Replaces heavy inline header/hero copy without truncating it (native `title=` clipped long
 * strings and never wrapped). `title` gives the popover an optional heading; `align="right"` flips
 * the popover to open leftward for dots that sit near the right screen edge.
 */
export function InfoDot({ text, title, align = "left" }: { text: React.ReactNode; title?: string; align?: "left" | "right" }) {
  const [open, setOpen] = useState(false);
  const popId = useId();
  const wrapRef = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    <span className="info-dot-wrap" ref={wrapRef}>
      <button
        type="button"
        className="info-dot"
        aria-label={title ? `${title} — more information` : "More information"}
        aria-expanded={open}
        aria-describedby={popId}
        onClick={(e) => { e.stopPropagation(); setOpen((o) => !o); }}
      >
        ⓘ
      </button>
      <span id={popId} className={"info-dot-pop" + (open ? " open" : "") + (align === "right" ? " right" : "")} role="note">
        {title && <b className="info-dot-pop-title">{title}</b>}
        {text}
      </span>
    </span>
  );
}

/* ============================================================================
   RichText + MarkdownView (gap #58) — an XSS-safe, dependency-free rich-text
   field for free-text / clause / notes inputs. To stay CSP- and XSS-safe with
   NO external library it is a lightweight MARKDOWN editor: a small toolbar
   (bold · italic · bullet · numbered · link) that edits and STORES a markdown
   string (the same string flows through the existing API calls — no backend
   change), paired with `MarkdownView`, a strict-whitelist renderer.

   MarkdownView NEVER uses dangerouslySetInnerHTML: it parses markdown into React
   elements from a fixed whitelist (p, strong, em, ul/ol/li, a[href], br). React
   escapes all text content, and hrefs are scheme-checked, so injected HTML or
   javascript:/data: URLs can never execute.
   ============================================================================ */

/** Allow only http(s)/mailto and site-relative (#, /) hrefs. Returns null for
 *  anything else (javascript:, data:, vbscript:, …) so the link degrades to text. */
export function sanitizeHref(href: string): string | null {
  const t = (href || "").trim();
  if (!t) return null;
  if (/^(https?:|mailto:)/i.test(t)) return t;
  if (/^[/#]/.test(t)) return t;
  return null;
}

/** Render inline markdown (**bold**, *italic*, [text](href)) to escaped React nodes. */
function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const re = /(\*\*([^*]+)\*\*)|(\*([^*]+)\*)|(\[([^\]]+)\]\(([^)\s]+)\))/;
  let rest = text;
  let k = 0;
  while (rest.length) {
    const m = re.exec(rest);
    if (!m) { nodes.push(rest); break; }
    if (m.index > 0) nodes.push(rest.slice(0, m.index));
    if (m[1]) {
      nodes.push(<strong key={`${keyPrefix}-b${k}`}>{renderInline(m[2], `${keyPrefix}-b${k}i`)}</strong>);
    } else if (m[3]) {
      nodes.push(<em key={`${keyPrefix}-i${k}`}>{renderInline(m[4], `${keyPrefix}-i${k}i`)}</em>);
    } else {
      const href = sanitizeHref(m[7]);
      if (href) {
        nodes.push(
          <a key={`${keyPrefix}-l${k}`} href={href} target="_blank" rel="noopener noreferrer">{m[6]}</a>,
        );
      } else {
        nodes.push(m[6]); // unsafe scheme → render the link text only, inert
      }
    }
    k += 1;
    rest = rest.slice(m.index + m[0].length);
  }
  return nodes;
}

/** Strict-whitelist markdown renderer. Safe by construction (no raw HTML). */
export function MarkdownView({ md, className, empty }: {
  md?: string | null; className?: string; empty?: React.ReactNode;
}) {
  const text = (md ?? "").replace(/\r\n/g, "\n");
  if (!text.trim()) {
    return <div className={`md-view${className ? " " + className : ""}`}>{empty ?? <span className="muted">—</span>}</div>;
  }
  const lines = text.split("\n");
  const isUl = (l: string) => /^\s*[-*]\s+/.test(l);
  const isOl = (l: string) => /^\s*\d+\.\s+/.test(l);
  const blocks: React.ReactNode[] = [];
  let i = 0;
  let b = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }
    if (isUl(line)) {
      const items: string[] = [];
      while (i < lines.length && isUl(lines[i])) { items.push(lines[i].replace(/^\s*[-*]\s+/, "")); i += 1; }
      blocks.push(<ul key={`b${b}`}>{items.map((it, j) => <li key={j}>{renderInline(it, `b${b}-${j}`)}</li>)}</ul>);
    } else if (isOl(line)) {
      const items: string[] = [];
      while (i < lines.length && isOl(lines[i])) { items.push(lines[i].replace(/^\s*\d+\.\s+/, "")); i += 1; }
      blocks.push(<ol key={`b${b}`}>{items.map((it, j) => <li key={j}>{renderInline(it, `b${b}-${j}`)}</li>)}</ol>);
    } else {
      const para: string[] = [];
      while (i < lines.length && lines[i].trim() && !isUl(lines[i]) && !isOl(lines[i])) { para.push(lines[i]); i += 1; }
      const inner: React.ReactNode[] = [];
      para.forEach((p, j) => {
        if (j > 0) inner.push(<br key={`br${b}-${j}`} />);
        inner.push(...renderInline(p, `p${b}-${j}`));
      });
      blocks.push(<p key={`b${b}`}>{inner}</p>);
    }
    b += 1;
  }
  return <div className={`md-view${className ? " " + className : ""}`}>{blocks}</div>;
}

/** Controlled markdown editor with a small formatting toolbar and a Preview toggle. */
export function RichText({
  value, onChange, rows = 5, placeholder, id, ariaLabel, disabled,
}: {
  value: string;
  onChange: (v: string) => void;
  rows?: number;
  placeholder?: string;
  id?: string;
  ariaLabel?: string;
  disabled?: boolean;
}) {
  const taRef = useRef<HTMLTextAreaElement>(null);
  const [preview, setPreview] = useState(false);

  const surround = (before: string, after: string, ph: string) => {
    const ta = taRef.current;
    if (!ta) return;
    const start = ta.selectionStart ?? value.length;
    const end = ta.selectionEnd ?? value.length;
    const sel = value.slice(start, end) || ph;
    const next = value.slice(0, start) + before + sel + after + value.slice(end);
    onChange(next);
    requestAnimationFrame(() => {
      ta.focus();
      ta.selectionStart = start + before.length;
      ta.selectionEnd = start + before.length + sel.length;
    });
  };

  const prefixLines = (make: (i: number) => string) => {
    const ta = taRef.current;
    if (!ta) return;
    const start = ta.selectionStart ?? 0;
    const end = ta.selectionEnd ?? 0;
    const lineStart = value.lastIndexOf("\n", start - 1) + 1;
    const nl = value.indexOf("\n", end);
    const lineEnd = nl === -1 ? value.length : nl;
    const block = value.slice(lineStart, lineEnd) || "";
    const rebuilt = block.split("\n").map((l, idx) => make(idx) + l).join("\n");
    const next = value.slice(0, lineStart) + rebuilt + value.slice(lineEnd);
    onChange(next);
    requestAnimationFrame(() => {
      ta.focus();
      ta.selectionStart = lineStart;
      ta.selectionEnd = lineStart + rebuilt.length;
    });
  };

  const insertLink = () => {
    const url = window.prompt("Link URL (https://…)");
    if (!url) return;
    const href = sanitizeHref(url);
    if (!href) { window.alert("Only http(s), mailto or relative links are allowed."); return; }
    surround("[", `](${href})`, "link text");
  };

  const TbBtn = ({ label, title, onClick }: { label: React.ReactNode; title: string; onClick: () => void }) => (
    <button type="button" className="rt-tb-btn" title={title} aria-label={title}
      disabled={disabled || preview} onMouseDown={(e) => e.preventDefault()} onClick={onClick}>
      {label}
    </button>
  );

  return (
    <div className={`rt${disabled ? " disabled" : ""}`}>
      <div className="rt-toolbar" role="toolbar" aria-label="Text formatting">
        <TbBtn label={<b>B</b>} title="Bold" onClick={() => surround("**", "**", "bold text")} />
        <TbBtn label={<i>I</i>} title="Italic" onClick={() => surround("*", "*", "italic text")} />
        <TbBtn label="• List" title="Bullet list" onClick={() => prefixLines(() => "- ")} />
        <TbBtn label="1. List" title="Numbered list" onClick={() => prefixLines((i) => `${i + 1}. `)} />
        <TbBtn label="Link" title="Insert link" onClick={insertLink} />
        <span className="rt-tb-spacer" />
        <button type="button" className={`rt-tb-btn rt-tb-toggle${preview ? " active" : ""}`}
          aria-pressed={preview} onClick={() => setPreview((p) => !p)}>
          {preview ? "Write" : "Preview"}
        </button>
      </div>
      {preview ? (
        <div className="rt-preview"><MarkdownView md={value} empty={<span className="muted">Nothing to preview.</span>} /></div>
      ) : (
        <textarea
          ref={taRef} id={id} className="rt-textarea mono" rows={rows} value={value}
          placeholder={placeholder} aria-label={ariaLabel} disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
      <div className="rt-hint">Markdown — **bold**, *italic*, - lists, [links](https://…). Stored as text.</div>
    </div>
  );
}

/* ============================================================================
   Select + CodeSelect — shared dropdowns with two governed conveniences:
   (1) AUTO-SINGLE: when exactly one option is available (e.g. a conditional
       dropdown has narrowed to one), it is auto-selected so the user never has
       to open a one-item list.
   (2) MASTER DEFAULT (CodeSelect only): when the field is empty, pre-select the
       value an admin marked default on the CODE_VALUE master (isDefault).
       Single-option auto-fill takes precedence over the default.
   Both fire only when the field is empty / its value isn't among the options —
   they never override a value the user (or loaded data) already set.
   ========================================================================== */

export type SelectOption = { code: string; label: string };

function normalizeOptions(options: Array<SelectOption | string>): SelectOption[] {
  return (options || []).map((o) => (typeof o === "string" ? { code: o, label: o } : o));
}

export function Select({
  value, onChange, options, placeholder, autoSingle = true, disabled, ariaLabel, id, className,
}: {
  value: string;
  onChange: (v: string) => void;
  options: Array<SelectOption | string>;
  placeholder?: string;
  autoSingle?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  id?: string;
  className?: string;
}) {
  const opts = normalizeOptions(options);
  const codesKey = opts.map((o) => o.code).join("|");
  const inList = opts.some((o) => o.code === value);
  useEffect(() => {
    if (!autoSingle || disabled) return;
    if (opts.length === 1 && (!value || !inList) && value !== opts[0].code) {
      onChange(opts[0].code);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codesKey, value, autoSingle, disabled]);
  const single = autoSingle && opts.length === 1;
  return (
    <select id={id} className={className} aria-label={ariaLabel} value={value} disabled={disabled}
      onChange={(e) => onChange(e.target.value)}>
      {placeholder != null && !single && <option value="">{placeholder}</option>}
      {opts.map((o) => <option key={o.code} value={o.code}>{o.label}</option>)}
    </select>
  );
}

export function CodeSelect({
  domain, value, onChange, placeholder, autoSingle = true, disabled, ariaLabel, id, className, filter,
}: {
  domain: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  autoSingle?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  id?: string;
  className?: string;
  /** Optional client-side narrowing (a conditional dropdown); pairs naturally with auto-single. */
  filter?: (code: string, label: string) => boolean;
}) {
  const values = useCodes(domain);
  const shown = filter ? values.filter((v) => filter(v.code, v.label)) : values;
  const opts = shown.map((v) => ({ code: v.code, label: v.label }));
  const codesKey = opts.map((o) => o.code).join("|");
  const inList = opts.some((o) => o.code === value);
  // The master default is applied AT MOST ONCE — the first time real options are available. This
  // pre-fills an empty field, but never fights a user who deliberately clears back to the empty /
  // "meaningful blank" state (unsecured, auto-classify, …): once consumed, we don't re-apply.
  const defaultApplied = useRef(false);
  useEffect(() => {
    // Single-option auto-fill is handled by the inner <Select>; here we only apply the admin
    // default when the field is empty and there is a genuine multi-option choice.
    if (disabled || defaultApplied.current) return;
    if (opts.length <= 1) return;          // wait until the real (loaded) option set is present
    if (value && inList) { defaultApplied.current = true; return; }  // had a value → never override
    if (!value) {
      const def = shown.find((v) => v.isDefault);
      if (def) onChange(def.code);
      defaultApplied.current = true;       // first real opportunity consumed, with or without a default
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codesKey, value, disabled]);
  return (
    <Select value={value} onChange={onChange} options={opts} placeholder={placeholder}
      autoSingle={autoSingle} disabled={disabled} ariaLabel={ariaLabel} id={id} className={className} />
  );
}

/* ============================================================================
   DatePicker — a dependency-free, keyboard-navigable calendar that replaces the
   native <input type="date"> (whose popup is browser-dependent and often clumsy).
   Contract mirrors Select so it drops straight into <Field>: value is an ISO
   "YYYY-MM-DD" string (what every backend already consumes), onChange(v) with
   v === "" meaning cleared. Supports min/max (ISO strings), a Today shortcut, and
   full arrow-key / PageUp-Down / Enter / Esc navigation with proper ARIA roles.
   ========================================================================== */

const DP_WD = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const DP_MO = ["January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December"];
function dpPad2(n: number) { return n < 10 ? `0${n}` : `${n}`; }
function dpToISO(y: number, m: number, d: number) { return `${y}-${dpPad2(m + 1)}-${dpPad2(d)}`; } // m is 0-based
function dpParse(s?: string): { y: number; m: number; d: number } | null {
  if (!s) return null;
  const mt = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  return mt ? { y: +mt[1], m: +mt[2] - 1, d: +mt[3] } : null;
}
function dpFmt(s?: string): string {
  const p = dpParse(s);
  return p ? `${dpPad2(p.d)} ${DP_MO[p.m].slice(0, 3)} ${p.y}` : "";
}
function dpNormMonth(y: number, m: number): { y: number; m: number } {
  const d = new Date(y, m, 1);
  return { y: d.getFullYear(), m: d.getMonth() };
}

export function DatePicker({
  value, onChange, disabled, ariaLabel, id, className, min, max, placeholder = "Select date",
}: {
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  ariaLabel?: string;
  id?: string;
  className?: string;
  /** ISO YYYY-MM-DD bounds; days outside are disabled. */
  min?: string;
  max?: string;
  placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const now = new Date();
  const todayISO = dpToISO(now.getFullYear(), now.getMonth(), now.getDate());
  const [view, setView] = useState(() => {
    const p = dpParse(value);
    return p ? { y: p.y, m: p.m } : { y: now.getFullYear(), m: now.getMonth() };
  });
  const [focusISO, setFocusISO] = useState<string>(dpParse(value) ? value : todayISO);
  const wrapRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);

  // Follow the value when it changes externally (form load / reset).
  useEffect(() => { const p = dpParse(value); if (p) setView({ y: p.y, m: p.m }); }, [value]);

  // Close on outside click.
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  // Keep DOM focus on the roving day when navigating by keyboard.
  useEffect(() => {
    if (!open || !gridRef.current) return;
    const el = gridRef.current.querySelector<HTMLButtonElement>(`button[data-iso="${focusISO}"]`);
    el?.focus();
  }, [open, focusISO, view.y, view.m]);

  const outOfRange = (iso: string) => (!!min && iso < min) || (!!max && iso > max);
  const commit = (iso: string) => { if (outOfRange(iso)) return; onChange(iso); setOpen(false); };
  const moveFocus = (deltaDays: number) => {
    const p = dpParse(focusISO);
    if (!p) return;
    const d = new Date(p.y, p.m, p.d + deltaDays);
    setFocusISO(dpToISO(d.getFullYear(), d.getMonth(), d.getDate()));
    setView({ y: d.getFullYear(), m: d.getMonth() });
  };
  const onGridKey = (e: React.KeyboardEvent) => {
    switch (e.key) {
      case "ArrowLeft": e.preventDefault(); moveFocus(-1); break;
      case "ArrowRight": e.preventDefault(); moveFocus(1); break;
      case "ArrowUp": e.preventDefault(); moveFocus(-7); break;
      case "ArrowDown": e.preventDefault(); moveFocus(7); break;
      case "PageUp": e.preventDefault(); setView((v) => dpNormMonth(v.y, v.m - 1)); break;
      case "PageDown": e.preventDefault(); setView((v) => dpNormMonth(v.y, v.m + 1)); break;
      case "Enter": case " ": e.preventDefault(); commit(focusISO); break;
      case "Escape": e.preventDefault(); setOpen(false); break;
    }
  };
  const openPopup = () => {
    if (disabled) return;
    if (!open) {
      const start = dpParse(value) ? value : todayISO;   // never focus a non-ISO value
      setFocusISO(start);
      const p = dpParse(start)!;   // start is a valid ISO by construction
      setView({ y: p.y, m: p.m });
    }
    setOpen((o) => !o);
  };

  const dim = new Date(view.y, view.m + 1, 0).getDate();
  const lead = new Date(view.y, view.m, 1).getDay();
  const cells: (number | null)[] = [];
  for (let i = 0; i < lead; i++) cells.push(null);
  for (let d = 1; d <= dim; d++) cells.push(d);
  while (cells.length % 7 !== 0) cells.push(null);

  return (
    <div className={`datepicker${className ? ` ${className}` : ""}`} ref={wrapRef}>
      <button
        type="button" id={id} className="dp-trigger" aria-label={ariaLabel}
        aria-haspopup="dialog" aria-expanded={open} disabled={disabled} onClick={openPopup}
      >
        <span className={value ? "" : "dp-ph"}>{value ? dpFmt(value) : placeholder}</span>
        <span className="dp-ico" aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="dp-pop" role="dialog" aria-label={ariaLabel || "Choose a date"}>
          <div className="dp-head">
            <button type="button" className="dp-nav" aria-label="Previous year" onClick={() => setView((v) => dpNormMonth(v.y - 1, v.m))}>«</button>
            <button type="button" className="dp-nav" aria-label="Previous month" onClick={() => setView((v) => dpNormMonth(v.y, v.m - 1))}>‹</button>
            <div className="dp-title" aria-live="polite">{DP_MO[view.m]} {view.y}</div>
            <button type="button" className="dp-nav" aria-label="Next month" onClick={() => setView((v) => dpNormMonth(v.y, v.m + 1))}>›</button>
            <button type="button" className="dp-nav" aria-label="Next year" onClick={() => setView((v) => dpNormMonth(v.y + 1, v.m))}>»</button>
          </div>
          <div className="dp-wd">{DP_WD.map((w) => <span key={w}>{w}</span>)}</div>
          <div className="dp-grid" role="grid" ref={gridRef} onKeyDown={onGridKey}>
            {cells.map((d, i) => {
              if (d == null) return <span key={i} className="dp-empty" aria-hidden="true" />;
              const iso = dpToISO(view.y, view.m, d);
              const isSel = iso === value;
              const isToday = iso === todayISO;
              const isFocus = iso === focusISO;
              const dis = outOfRange(iso);
              return (
                <button
                  key={i} type="button" data-iso={iso} role="gridcell"
                  aria-selected={isSel} aria-current={isToday ? "date" : undefined}
                  tabIndex={isFocus ? 0 : -1} disabled={dis}
                  className={`dp-day${isSel ? " sel" : ""}${isToday ? " today" : ""}`}
                  onClick={() => commit(iso)}
                >{d}</button>
              );
            })}
          </div>
          <div className="dp-foot">
            <button type="button" className="dp-quick" disabled={outOfRange(todayISO)} onClick={() => commit(todayISO)}>Today</button>
            {value && <button type="button" className="dp-quick dp-clear" onClick={() => { onChange(""); setOpen(false); }}>Clear</button>}
          </div>
        </div>
      )}
    </div>
  );
}

/* ============================================================================
   EntityPicker + Workspace + MultiFileInput - the compact "top-of-page picker"
   primitives. Many entity-scoped screens today reserve the LEFT HALF of the page
   (`grid cols-2`) for a deal/obligor/case search+list, leaving the detail cramped
   in the right half. These primitives replace that with a compact searchable
   picker pinned at the TOP, freeing the FULL width for the workspace below.

   - EntityPicker: a searchable single-select combobox (ARIA combobox + listbox,
     aria-activedescendant roving, typeahead filter on label/sublabel/meta). NOT
     the native <Select>; matches the a11y quality of Tabs (roving focus, arrow /
     enter / escape, outside-click close).
   - Workspace: a thin layout wrapper - the picker (+ optional right-aligned
     actions) in a compact header bar, then full-width children below. The picker
     itself is the "change" affordance. Exported also as PickerWorkspace.
   - MultiFileInput: a controlled <input type="file" multiple> wrapper that
     surfaces File[] via onChange, shows the selected count / names, and an
     optional per-file status list. Reused by Doc-Intel and Counterparties.
   ============================================================================ */

export type EntityPickerItem = {
  id: string;
  label: string;
  sublabel?: string;
  meta?: string;
};

export function EntityPicker({
  items, value, onChange, placeholder = "Select", label, ariaLabel,
  loading, recentIds, disabled, id, className,
}: {
  items: EntityPickerItem[];
  value: string | null;
  onChange: (id: string) => void;
  placeholder?: string;
  label?: string;
  ariaLabel?: string;
  loading?: boolean;
  recentIds?: string[];
  disabled?: boolean;
  id?: string;
  className?: string;
}) {
  const rid = useId();
  const baseId = id ?? rid;
  const listId = `${baseId}-list`;
  const labelId = label ? `${baseId}-lbl` : undefined;

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const wrapRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const selected = items.find((it) => it.id === value) ?? null;

  // Ordered display list: keyword-filter by label / sublabel / meta. When the
  // query is empty and recentIds are given, float those to the top under a
  // "Recent" divider; `recentCount` tells the renderer where the divider sits.
  const { display, recentCount } = useMemo(() => {
    const q = query.trim().toLowerCase();
    const match = (it: EntityPickerItem) =>
      !q ||
      it.label.toLowerCase().includes(q) ||
      (it.sublabel ? it.sublabel.toLowerCase().includes(q) : false) ||
      (it.meta ? it.meta.toLowerCase().includes(q) : false);
    const matched = items.filter(match);
    if (!q && recentIds && recentIds.length) {
      const recent: EntityPickerItem[] = [];
      for (const r of recentIds) {
        const it = matched.find((m) => m.id === r);
        if (it) recent.push(it);
      }
      const recentSet = new Set(recent.map((r) => r.id));
      const rest = matched.filter((m) => !recentSet.has(m.id));
      return { display: [...recent, ...rest], recentCount: recent.length };
    }
    return { display: matched, recentCount: 0 };
  }, [items, query, recentIds]);

  // Any change to the filtered shape returns the active row to the top.
  useEffect(() => { setActiveIndex(0); }, [query]);

  // Clamp the active row whenever the display list shrinks for ANY reason (not just a
  // query/open change — e.g. the caller passes fewer items), so aria-activedescendant never
  // points past the end and Enter stays actionable.
  useEffect(() => {
    setActiveIndex((i) => Math.min(i, Math.max(0, display.length - 1)));
  }, [display.length]);

  // On open: clear the filter, seed the active row to the current selection, and
  // move focus into the filter input.
  useEffect(() => {
    if (!open) return;
    setQuery("");
    const selIdx = display.findIndex((it) => it.id === value);
    setActiveIndex(selIdx >= 0 ? selIdx : 0);
    const raf = requestAnimationFrame(() => inputRef.current?.focus());
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Close on an outside click (no refocus - the pointer is elsewhere).
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  // Keep the active option scrolled into view as it moves.
  useEffect(() => {
    if (!open) return;
    listRef.current?.querySelector<HTMLElement>('[data-active="true"]')?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open, display.length]);

  const close = useCallback((refocus: boolean) => {
    setOpen(false);
    if (refocus) triggerRef.current?.focus();
  }, []);

  const pick = useCallback((it: EntityPickerItem | undefined) => {
    if (!it) return;
    onChange(it.id);
    close(true);
  }, [onChange, close]);

  const onInputKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActiveIndex((i) => Math.min(display.length - 1, i + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActiveIndex((i) => Math.max(0, i - 1)); }
    else if (e.key === "Home") { e.preventDefault(); setActiveIndex(0); }
    else if (e.key === "End") { e.preventDefault(); setActiveIndex(Math.max(0, display.length - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); pick(display[activeIndex]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(true); }
    else if (e.key === "Tab") { setOpen(false); }
  };

  const contextName = ariaLabel ?? label ?? "Selection";
  const stateName = selected ? selected.label : (loading ? "loading" : "none selected");
  const activeOptionId = display.length ? `${baseId}-opt-${activeIndex}` : undefined;

  return (
    <div className={`entity-picker${disabled ? " disabled" : ""}${className ? " " + className : ""}`} ref={wrapRef}>
      {label && <span className="entity-picker-label" id={labelId}>{label}</span>}
      <button
        ref={triggerRef}
        type="button"
        id={baseId}
        className={`entity-picker-trigger${open ? " open" : ""}${selected ? "" : " placeholder"}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`${contextName}: ${stateName}`}
        disabled={disabled}
        onClick={() => { if (!disabled) setOpen((o) => !o); }}
        onKeyDown={(e) => { if (!open && e.key === "ArrowDown") { e.preventDefault(); setOpen(true); } }}
      >
        <span className="entity-picker-value">
          {selected ? (
            <>
              <span className="entity-picker-value-label">{selected.label}</span>
              {selected.meta && <span className="entity-picker-value-meta">{selected.meta}</span>}
            </>
          ) : (loading ? "Loading" : placeholder)}
        </span>
        <span className="entity-picker-caret" aria-hidden="true" />
      </button>

      {open && (
        <div className="entity-picker-menu" role="presentation">
          <div className="entity-picker-search">
            <input
              ref={inputRef}
              className="entity-picker-search-input"
              type="text"
              role="combobox"
              aria-expanded="true"
              aria-controls={listId}
              aria-autocomplete="list"
              aria-activedescendant={activeOptionId}
              aria-label={`Filter ${label ?? ariaLabel ?? "options"}`}
              value={query}
              placeholder="Type to filter"
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={onInputKey}
            />
          </div>
          <ul
            className="entity-picker-list" role="listbox" id={listId}
            aria-label={label ?? ariaLabel ?? "Options"} ref={listRef}
          >
            {loading ? (
              <li className="entity-picker-msg">Loading</li>
            ) : display.length === 0 ? (
              <li className="entity-picker-msg">{items.length === 0 ? "Nothing to pick yet" : "No matches"}</li>
            ) : (
              display.map((it, i) => {
                const isActive = i === activeIndex;
                const isSelected = it.id === value;
                return (
                  <React.Fragment key={it.id}>
                    {recentCount > 0 && i === 0 && <li className="entity-picker-group" role="presentation">Recent</li>}
                    {recentCount > 0 && i === recentCount && <li className="entity-picker-group" role="presentation">All</li>}
                    <li
                      id={`${baseId}-opt-${i}`}
                      role="option"
                      aria-selected={isSelected}
                      data-active={isActive ? "true" : undefined}
                      className={`entity-picker-opt${isActive ? " active" : ""}${isSelected ? " selected" : ""}`}
                      onMouseEnter={() => setActiveIndex(i)}
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => pick(it)}
                    >
                      <span className="entity-picker-opt-main">
                        <span className="entity-picker-opt-label">{it.label}</span>
                        {it.sublabel && <span className="entity-picker-opt-sub">{it.sublabel}</span>}
                      </span>
                      {it.meta && <span className="entity-picker-opt-meta">{it.meta}</span>}
                    </li>
                  </React.Fragment>
                );
              })
            )}
          </ul>
        </div>
      )}
    </div>
  );
}

/**
 * Workspace - a thin layout wrapper: the picker (+ optional right-aligned actions)
 * in a compact header bar, then full-width children below. Replaces a screen's
 * `grid cols-2` with `<Workspace picker={<EntityPicker .../>}>{fullWidthDetail}</Workspace>`.
 * Screens may also drop an EntityPicker at the top directly without this wrapper.
 */
export function Workspace({ picker, actions, children }: {
  picker: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="picker-workspace">
      <div className="picker-workspace-bar">
        <div className="picker-workspace-picker">{picker}</div>
        {actions && <div className="picker-workspace-actions">{actions}</div>}
      </div>
      <div className="picker-workspace-body">{children}</div>
    </div>
  );
}
export { Workspace as PickerWorkspace };

export type MultiFileStatus = "pending" | "done" | "error";

function multiFileSize(n: number): string {
  if (!Number.isFinite(n)) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * MultiFileInput - a controlled multi-file upload control. Surfaces the picked
 * File[] via onChange, renders the selected count + names, and an optional
 * per-file status keyed by File.name. Pass `files` to make it fully controlled
 * (parent owns state); omit it to let the component hold its own selection.
 */
export function MultiFileInput({
  onChange, accept, multiple = true, disabled, buttonLabel = "Choose files",
  files, status, id, ariaLabel, hint, showSize = true,
}: {
  onChange: (files: File[]) => void;
  accept?: string;
  multiple?: boolean;
  disabled?: boolean;
  buttonLabel?: React.ReactNode;
  /** Controlled selected files (parent owns state). Falls back to internal state if omitted. */
  files?: File[];
  /** Optional per-file status keyed by File.name. */
  status?: Record<string, MultiFileStatus>;
  id?: string;
  ariaLabel?: string;
  hint?: string;
  showSize?: boolean;
}) {
  const rid = useId();
  const inputId = id ?? rid;
  const inputRef = useRef<HTMLInputElement>(null);
  const [internal, setInternal] = useState<File[]>([]);
  const shown = files ?? internal;

  const emit = (next: File[]) => {
    if (files === undefined) setInternal(next);
    onChange(next);
  };

  const clear = () => {
    if (inputRef.current) inputRef.current.value = "";
    emit([]);
  };

  const statusLabel: Record<MultiFileStatus, string> = { pending: "Pending", done: "Done", error: "Error" };

  return (
    <div className={`multifile${disabled ? " disabled" : ""}`}>
      <div className="multifile-controls">
        <label className={`multifile-btn${disabled ? " disabled" : ""}`}>
          <span>{buttonLabel}</span>
          <input
            ref={inputRef}
            id={inputId}
            className="multifile-input-hidden"
            type="file"
            multiple={multiple}
            accept={accept}
            disabled={disabled}
            aria-label={ariaLabel ?? "Upload files"}
            onChange={(e) => emit(Array.from(e.target.files ?? []))}
          />
        </label>
        <span className="multifile-count" aria-live="polite">
          {shown.length === 0 ? "No files selected" : `${shown.length} file${shown.length === 1 ? "" : "s"} selected`}
        </span>
        {shown.length > 0 && !disabled && (
          <button type="button" className="multifile-clear" onClick={clear}>Clear</button>
        )}
      </div>
      {hint && <div className="multifile-hint">{hint}</div>}
      {shown.length > 0 && (
        <ul className="multifile-files">
          {shown.map((f, i) => {
            const st = status?.[f.name];
            return (
              <li key={`${f.name}-${i}`} className="multifile-file">
                <span className="multifile-file-name" title={f.name}>{f.name}</span>
                {showSize && <span className="multifile-file-size">{multiFileSize(f.size)}</span>}
                {st && <span className={`multifile-status ${st}`}>{statusLabel[st]}</span>}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
