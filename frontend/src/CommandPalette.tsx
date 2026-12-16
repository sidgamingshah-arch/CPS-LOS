/**
 * Universal search palette (⌘K / Ctrl-K). Fuzzy jump across every workbench and every screen
 * — each screen listed as the workbench tab it is ("<Workbench> › <Tab>", matched on its
 * registry label too), any Case rows the shell hands in and Credit Intel under Assistant (rows from
 * workbenches.ts paletteEntries) — plus live directory data: counterparties, deals, borrower
 * groups, jurisdictions / rule packs, country limits and portfolio exposures. A screen row opens
 * its canonical route; a workbench row opens its alias (`wb-…`), which the shell resolves to the
 * reader's tab. Keyboard-first: arrows to move, Enter to go, Esc to close. Directory data is
 * fetched lazily on first open and cached for the session. The last few chosen targets are
 * persisted to localStorage and surfaced as a "Recent" section when the query is empty.
 */
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { config, counterparty, initiation, limits, origination, portfolio } from "./api";
import type { NavOpts } from "./app-context";
import { trapDialog } from "./ui";

export type NavTarget = { key: string; label: string };

/** The section of the palette's Case rows (the stage hubs once were; they are retired, so none is handed in today). */
const CASE_SECTION = "Case";

/** A navigation row's kind (workbenches.ts PaletteKind). */
type NavKind = "screen" | "case" | "workbench" | "assistant";

/**
 * One navigation row the shell hands in. `kind` defaults from the section (Case → case, else screen); `meta` is the
 * grey text beside the label (default: the section); `terms` are extra strings a query matches.
 */
export type PaletteNavRow = { section: string; key: string; label: string; kind?: NavKind; meta?: string; terms?: string[] };

type Row =
  | { kind: "recent"; view: string; label: string; meta: string; ref?: string; opts?: NavOpts }
  /** A workbench tab (a screen, at its canonical route). */
  | { kind: "screen"; key: string; label: string; section: string; meta: string }
  /** A Case-section row (registry group "Case"), ahead of the screens. The stage hubs were these; none is handed in today. */
  | { kind: "case"; key: string; label: string; section: string; meta: string }
  /** A workbench (its key is the alias the shell resolves to the reader's tab). */
  | { kind: "workbench"; key: string; label: string; section: string; meta: string }
  /** A navigation screen in no workbench (Credit Intel, whose home is the dock). */
  | { kind: "assistant"; key: string; label: string; section: string; meta: string }
  | { kind: "counterparty"; label: string; meta: string; ref?: string }
  | { kind: "deal"; label: string; meta: string; ref: string }
  | { kind: "group"; label: string; meta: string; ref?: string }
  | { kind: "jurisdiction"; label: string; meta: string }
  | { kind: "country"; label: string; meta: string; code?: string }
  | { kind: "exposure"; label: string; meta: string; name?: string };

// Where each row routes to, plus what we persist as a recent target. Directory hits carry the
// target's identity through the cp / focus / filter channels (contract §2.5–2.6), so picking a
// counterparty opens THAT counterparty rather than the bare Counterparties screen.
type Target = { view: string; ref?: string; opts?: NavOpts; label: string; meta: string };

function toTarget(row: Row): Target {
  switch (row.kind) {
    case "recent": return { view: row.view, ref: row.ref, opts: row.opts, label: row.label, meta: row.meta };
    case "screen":
    case "case":
    case "workbench":
    case "assistant": return { view: row.key, label: row.label, meta: row.meta };
    case "counterparty": return { view: "counterparties", opts: row.ref ? { cp: row.ref } : undefined, label: row.label, meta: row.meta };
    case "deal": return { view: "workspace", ref: row.ref, label: row.label, meta: row.meta };
    case "group": return { view: "groups", opts: row.ref ? { focus: `group:${row.ref}` } : undefined, label: row.label, meta: row.meta };
    case "jurisdiction": return { view: "rulepacks", label: row.label, meta: row.meta };
    case "country": return { view: "limits", opts: row.code ? { focus: `country:${row.code}` } : undefined, label: row.label, meta: row.meta };
    case "exposure": return { view: "exposures", opts: row.name ? { filter: `name:${row.name}` } : undefined, label: row.label, meta: row.meta };
  }
}

// ---- recent-target persistence (best-effort; never throws) ----
const RECENT_KEY = "helix.search.recent";
const RECENT_MAX = 5;

function loadRecent(): Target[] {
  try {
    const raw = localStorage.getItem(RECENT_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr.slice(0, RECENT_MAX) : [];
  } catch {
    return [];
  }
}

function saveRecent(list: Target[]) {
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, RECENT_MAX))); } catch { /* ignore */ }
}

export default function CommandPalette({
  open,
  onClose,
  screens,
  onPick,
  canOpen = () => true,
}: {
  open: boolean;
  onClose: () => void;
  screens: PaletteNavRow[];
  /** The shell's nav(view, ref?, opts?). */
  onPick: (view: string, ref?: string, opts?: NavOpts) => void;
  /**
   * The identity's canOpen (role scope + wholly-AI capability gate; a workbench key opens when any
   * of its tabs does). Screen rows, recent targets and directory hits whose landing screen the
   * identity cannot open are not offered at all — picking one used to bounce silently to the
   * landing screen.
   */
  canOpen?: (view: string) => boolean;
}) {
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const [cps, setCps] = useState<any[] | null>(null);
  const [deals, setDeals] = useState<any[] | null>(null);
  const [groups, setGroups] = useState<any[] | null>(null);
  const [jurisdictions, setJurisdictions] = useState<any[] | null>(null);
  const [countries, setCountries] = useState<any[] | null>(null);
  const [exposures, setExposures] = useState<any[] | null>(null);
  const [recent, setRecent] = useState<Target[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const baseId = useId();
  const listId = `${baseId}-list`;
  const optId = (i: number) => `${baseId}-opt-${i}`;

  // Refresh directory data every time the palette opens; refresh recents. The dynamic
  // directories (counterparties, deals, groups, exposures) are re-fetched on EACH open so an
  // entity created earlier in the session is immediately searchable — the previous
  // fetch-once-per-session cache left, e.g., a just-onboarded counterparty invisible until a
  // full reload. The config-level directories (jurisdictions, country limits) change rarely, so
  // they stay fetch-once to avoid needless calls.
  useEffect(() => {
    if (!open) return;
    setQ("");
    setActive(0);
    setRecent(loadRecent());
    // Refetch the dynamic directories on every open so newly-created records are searchable, but
    // keep the previously-loaded data on a transient failure (never blank a good directory to []).
    counterparty.list().then(setCps).catch(() => setCps((p) => p ?? []));
    origination.list().then(setDeals).catch(() => setDeals((p) => p ?? []));
    initiation.listGroups().then(setGroups).catch(() => setGroups((p) => p ?? []));
    portfolio.exposures().then(setExposures).catch(() => setExposures((p) => p ?? []));
    if (jurisdictions === null) config.jurisdictions().then(setJurisdictions).catch(() => setJurisdictions([]));
    if (countries === null) limits.countries().then(setCountries).catch(() => setCountries([]));
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  // A real modal dialog: focus moves to the search input, Tab stays inside, Escape closes from
  // anywhere in it (a window listener, not the input's onKeyDown), and focus returns to whatever
  // opened it (the topbar search, or the element focused when ⌘K was pressed).
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  useEffect(() => {
    if (!open) return;
    return trapDialog(dialogRef.current, () => onCloseRef.current(), { restoreFocus: true, initial: inputRef.current });
  }, [open]);

  const rows = useMemo<Row[]>(() => {
    const needle = q.trim().toLowerCase();
    const match = (s: string) => s.toLowerCase().includes(needle);
    const matchAny = (...vals: (string | undefined | null)[]) =>
      !needle || vals.some((v) => v != null && match(v));

    // Recent shortcuts only when the query is empty.
    const recentRows: Row[] = needle
      ? []
      : recent.filter((t) => canOpen(t.view))
        .map((t) => ({ kind: "recent", view: t.view, ref: t.ref, opts: t.opts, label: t.label, meta: t.meta }));

    // Directory hits route to a fixed screen (toTarget); offer a kind only when that screen opens.
    const may = (view: string) => canOpen(view);
    const screenRows: Row[] = screens
      .filter((s) => canOpen(s.key))
      .filter((s) => matchAny(s.label, s.section, ...(s.terms ?? [])))
      .map((s) => ({
        kind: s.kind ?? (s.section === CASE_SECTION ? "case" : "screen"),
        key: s.key, label: s.label, section: s.section, meta: s.meta ?? s.section,
      }));
    const caseRows = screenRows.filter((r) => r.kind === "case");
    const workbenchRows = screenRows.filter((r) => r.kind === "workbench");
    const plainScreenRows = screenRows.filter((r) => r.kind === "screen");
    const assistantRows = screenRows.filter((r) => r.kind === "assistant");

    const cpRows: Row[] = (may("counterparties") ? cps ?? [] : [])
      .filter((c) => matchAny(c.legalName, c.reference, c.recordType))
      .slice(0, 6)
      .map((c) => ({
        kind: "counterparty",
        label: c.legalName ?? c.reference,
        meta: `${c.reference ?? "—"} · ${c.recordType ?? "—"}`,
        ref: c.reference,
      }));

    const dealRows: Row[] = (may("workspace") ? deals ?? [] : [])
      .filter((d) => matchAny(d.reference, d.counterpartyName))
      .slice(0, 6)
      .map((d) => ({
        kind: "deal",
        label: d.reference,
        meta: `${d.counterpartyName ?? "—"} · ${d.status ?? ""}`,
        ref: d.reference,
      }));

    const groupRows: Row[] = (may("groups") ? groups ?? [] : [])
      .filter((g) => matchAny(g.groupName, g.name, g.reference))
      .slice(0, 5)
      .map((g) => ({
        kind: "group",
        label: g.groupName ?? g.name ?? g.reference ?? "Group",
        meta: `${g.reference ?? "—"} · group`,
        ref: g.reference ?? (g.id != null ? String(g.id) : undefined),
      }));

    const jurisdictionRows: Row[] = (may("rulepacks") ? jurisdictions ?? [] : [])
      .filter((j) => matchAny(j.name, j.label, j.code, j.jurisdiction))
      .slice(0, 6)
      .map((j) => ({
        kind: "jurisdiction",
        label: j.name ?? j.label ?? j.code ?? j.jurisdiction ?? "Jurisdiction",
        meta: `${j.code ?? j.jurisdiction ?? "—"} · rule packs`,
      }));

    const countryRows: Row[] = (may("limits") ? countries ?? [] : [])
      .filter((c) => matchAny(c.country, c.name, c.code))
      .slice(0, 5)
      .map((c) => ({
        kind: "country",
        label: c.country ?? c.name ?? c.code ?? "Country",
        meta: `${c.code ?? c.country ?? "—"} · country limit`,
        code: c.code ?? c.country ?? undefined,
      }));

    const exposureRows: Row[] = (may("exposures") ? exposures ?? [] : [])
      .filter((e) => matchAny(e.counterpartyName, e.reference, e.iracStage, e.stage))
      .slice(0, 5)
      .map((e) => ({
        kind: "exposure",
        label: e.counterpartyName ?? e.reference ?? "Exposure",
        meta: `${e.reference ?? "—"} · ${e.iracStage ?? e.stage ?? e.status ?? "exposure"}`,
        name: e.counterpartyName ?? undefined,
      }));

    return [
      ...recentRows,
      ...caseRows,
      ...workbenchRows,
      ...plainScreenRows,
      ...assistantRows,
      ...cpRows,
      ...dealRows,
      ...groupRows,
      ...jurisdictionRows,
      ...countryRows,
      ...exposureRows,
    ];
  }, [q, screens, recent, cps, deals, groups, jurisdictions, countries, exposures, canOpen]);

  useEffect(() => { if (active >= rows.length) setActive(0); }, [rows.length, active]);
  // Keep the active option visible while arrowing through a long list.
  useEffect(() => {
    if (!open) return;
    document.getElementById(optId(active))?.scrollIntoView({ block: "nearest" });
  }, [open, active]); // eslint-disable-line react-hooks/exhaustive-deps

  const recordRecent = useCallback((t: Target) => {
    setRecent((prev) => {
      const deduped = prev.filter((p) => !(p.view === t.view && p.ref === t.ref && p.label === t.label
        && JSON.stringify(p.opts ?? null) === JSON.stringify(t.opts ?? null)));
      const next = [t, ...deduped].slice(0, RECENT_MAX);
      saveRecent(next);
      return next;
    });
  }, []);

  const choose = useCallback(
    (row: Row) => {
      const t = toTarget(row);
      recordRecent(t);
      onPick(t.view, t.ref, t.opts);
      onClose();
    },
    [onPick, onClose, recordRecent],
  );

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, rows.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === "Enter") { e.preventDefault(); if (rows[active]) choose(rows[active]); }
  };

  if (!open) return null;

  // Render with section headers, preserving a flat index for arrow-nav. The
  // render order below MUST match the concatenation order of `rows` above.
  let idx = -1;
  const metaOf = (row: Row) => row.meta;
  const renderRow = (row: Row) => {
    idx += 1;
    const i = idx;
    return (
      <div
        key={`${row.kind}-${i}-${row.label}`}
        id={optId(i)} role="option" aria-selected={i === active}
        className={`cmdk-item${i === active ? " active" : ""}`}
        onMouseEnter={() => setActive(i)}
        onClick={() => choose(row)}
      >
        <span className={`ci-dot ci-${row.kind}`} aria-hidden="true" />
        <span>{row.label}</span>
        <span className="ci-meta">{metaOf(row)}</span>
      </div>
    );
  };

  const section = (title: string, kind: Row["kind"]) => {
    const items = rows.filter((r) => r.kind === kind);
    if (items.length === 0) return null;
    return (
      <div role="group" aria-label={title}>
        <div className="cmdk-section" aria-hidden="true">{title}</div>
        {items.map(renderRow)}
      </div>
    );
  };

  return (
    <div className="cmdk-scrim" onClick={onClose}>
      <div className="cmdk" ref={dialogRef} role="dialog" aria-modal="true" aria-label="Search screens, counterparties and deals"
        onClick={(e) => e.stopPropagation()} onKeyDown={onKey}>
        <div className="cmdk-input-row">
          <span className="ico" aria-hidden="true">⌕</span>
          <input
            ref={inputRef}
            aria-label="Search"
            role="combobox" aria-expanded={rows.length > 0} aria-controls={listId} aria-autocomplete="list"
            aria-activedescendant={rows[active] ? optId(active) : undefined}
            placeholder="Search everything — screens, borrowers, deals, groups, jurisdictions…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
        <div className="cmdk-list" id={listId} role={rows.length > 0 ? "listbox" : undefined} aria-label="Results">
          {rows.length === 0 && (
            <div className="cmdk-empty">
              {q ? `No matches for “${q}”.` : "Start typing to search across the platform."}
            </div>
          )}
          {section("Recent", "recent")}
          {section("Case", "case")}
          {section("Workbenches", "workbench")}
          {section("Screens", "screen")}
          {section("Assistant", "assistant")}
          {section("Counterparties", "counterparty")}
          {section("Deals", "deal")}
          {section("Borrower groups", "group")}
          {section("Jurisdictions & rule packs", "jurisdiction")}
          {section("Country limits", "country")}
          {section("Portfolio exposures", "exposure")}
        </div>
        <div className="cmdk-foot">
          <span><kbd>↑</kbd><kbd>↓</kbd> navigate</span>
          <span><kbd>↵</kbd> open</span>
          <span><kbd>esc</kbd> close</span>
        </div>
      </div>
    </div>
  );
}
