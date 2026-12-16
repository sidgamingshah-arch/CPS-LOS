/**
 * workbench-split.tsx — the split-pane workbenches (docs/WORKBENCH-IA-PLAN.md wave W4; workbenches.ts `split`):
 * Evidence & Financials (source documents left, figures right) and CAM Authoring Studio (memo left, version diff
 * right), side by side on a wide screen.
 *
 * App renders it around the page area in BOTH navigation modes (inside the always-mounted case-frame wrapper), so it
 * touches neither the case frame nor the workbench tab strip. On a screen that is not on a split side it renders the
 * page exactly as before — no wrapper, no toolbar. On a split side:
 *
 *   div.wb-split[data-workbench][data-split="on"|"off"][data-primary-side="left"|"right"]
 *     div.wb-split-bar[role=toolbar]                     only while side by side is POSSIBLE (below)
 *       button.btn.wb-split-toggle[aria-pressed]         "Side by side" — off by default, remembered per workbench
 *     div.wb-panes
 *       div.wb-pane[data-pane="primary"|"secondary"][data-side][data-tab]       the left slot, then the right slot
 *         div.wb-pane-tabs[role=group] > button.wb-pane-tab[data-tab][aria-pressed]   second pane, ≥ 2 openable tabs
 *         …the page. The routed (primary) page keeps its own PageHeader — the ONE `.page-header` on screen; the
 *         second pane's page shows the compact header.pane-header[data-pane="secondary"] (ui.tsx PageHeader).
 *
 * Side by side is POSSIBLE when the viewport is at least SPLIT_MIN_VIEWPORT (1280) px wide, the page area holds two
 * panes of SPLIT_MIN_PANE (520) px and the gap (a pinned screens panel can take that room away at 1280), and the
 * reader can open a tab on the other side (canOpen, exactly as the tab strip: a tab they cannot open is absent).
 * Otherwise the toolbar is absent and the view is single-pane, whatever the stored preference says.
 *
 * Lifecycle. The panes sit in two fixed slots (left, right), and each pane's tree has the same shape — [tab selector
 * slot, PaneScope (PaneContext + AppContext), Suspense, page] — so:
 *   - turning side by side on or off adds or removes only the OTHER slot: the routed page keeps its tree position and
 *     never remounts (back to full width as it was);
 *   - switching the second pane's tab replaces only that pane's page;
 *   - while side by side is on, the routed tab is remembered as its side's tab, so routing to the second pane's screen
 *     (the workbench strip, a stage tab, a link) swaps the two panes' roles without remounting either page.
 * The URL stays the routed tab's canonical route; the second pane's tab lives in localStorage only (SPLIT_PREFS_KEY).
 *
 * The second pane's page reads an AppContext whose `view` is its own screen and which carries no focus and no filter
 * (the URL's focus and filter belong to the routed screen), and a PaneContext that makes its PageHeader the compact
 * pane header. Each pane has its own Suspense with the shell's quiet fallback.
 */
import { Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { AppContext, useApp, type AppCtx } from "./app-context";
import { term, useNomenclature } from "./nomenclature";
import { PaneContext, type PaneValue } from "./pane-context";
import {
  SPLIT_MIN_VIEWPORT, loadSplitPrefs, otherSide, saveSplitPrefs, splitFits, splitOf, splitSecondary, splitSideTabs,
  withPaneTab, withSplitOn, type PaneSide, type SplitPref, type Workbench, type WorkbenchTab,
} from "./screens";
import { Button } from "./ui";
import { useScreenCanOpen, workbenchTabLabel } from "./workbench-tabs";

type Props = {
  /** The routed screen (ctx.view). */
  view: string;
  /** Renders a screen's page by key (App's ROUTES) — the second pane's page. */
  renderScreen: (key: string) => ReactNode;
  /** The quiet fallback while a pane's page chunk loads (App's PageLoading). */
  fallback: ReactNode;
  /** The routed page, inside its own Suspense (App's page area). */
  children: ReactNode;
};

export default function WorkbenchPanes({ view, renderScreen, fallback, children }: Props) {
  const at = splitOf(view);
  if (!at) return <>{children}</>;
  return <SplitPanes view={view} wb={at.wb} side={at.side} renderScreen={renderScreen} fallback={fallback}>{children}</SplitPanes>;
}

function SplitPanes({ view, wb, side, renderScreen, fallback, children }: Props & { wb: Workbench; side: PaneSide }) {
  useNomenclature();   // re-render when an approved rename arrives
  const can = useScreenCanOpen();
  const wide = useMinViewport(SPLIT_MIN_VIEWPORT);
  const ref = useRef<HTMLDivElement>(null);
  const width = useElementWidth(ref);
  const [prefs, setPrefs] = useState<Record<string, SplitPref>>(loadSplitPrefs);
  // Persist each change (never the first read back): the state is the truth for this page, the store best-effort.
  const loaded = useRef(prefs);
  useEffect(() => { if (prefs !== loaded.current) saveSplitPrefs(prefs); }, [prefs]);
  const pref = prefs[wb.key] ?? { on: false };
  const other = otherSide(side);
  const secondary = splitSecondary(view, can, pref[other]);
  const possible = wide && splitFits(width) && !!secondary;
  const on = possible && pref.on;
  const routedRemembered = pref[side];
  // While side by side is on, the routed tab is its side's remembered tab: routing to the other pane's screen then
  // finds both pages where they already are (the roles swap, nothing remounts).
  useEffect(() => {
    if (on && routedRemembered !== view) setPrefs((p) => withPaneTab(p, wb.key, side, view));
  }, [on, routedRemembered, view, wb.key, side]);

  const name = term(wb.label);
  const tabLabel = (t: WorkbenchTab | undefined) => (t ? term(workbenchTabLabel(t)) : "");
  const otherTabs = splitSideTabs(wb, other, can);
  const secondaryTab = otherTabs.find((t) => t.key === secondary);

  const slot = (s: PaneSide) => {
    if (s === side) {
      return (
        <div className="wb-pane" data-pane="primary" data-side={s} data-tab={view}
          role={on ? "region" : undefined} aria-label={on ? `${name}: ${tabLabel(wb.tabs.find((t) => t.key === view))}` : undefined}>
          {/* the tab-selector slot: empty here, so PaneScope is the second child in either role (no remount on a swap) */}
          {null}
          <PaneScope role="primary" view={view} side={s}>{children}</PaneScope>
        </div>
      );
    }
    if (!on || !secondary) return null;
    return (
      <div className="wb-pane" data-pane="secondary" data-side={s} data-tab={secondary}
        role="region" aria-label={`${name}: ${tabLabel(secondaryTab)} (second pane)`}>
        {otherTabs.length > 1 ? (
          <div className="wb-pane-tabs" role="group" aria-label={`${name}: second pane screens`}>
            {otherTabs.map((t) => (
              <button key={t.key} type="button" className="wb-pane-tab" data-tab={t.key} aria-pressed={t.key === secondary}
                onClick={() => setPrefs((p) => withPaneTab(p, wb.key, other, t.key))}>
                {tabLabel(t)}
              </button>
            ))}
          </div>
        ) : null}
        <PaneScope role="secondary" view={secondary} side={s}>
          <Suspense fallback={fallback}>{renderScreen(secondary)}</Suspense>
        </PaneScope>
      </div>
    );
  };

  return (
    <div ref={ref} className="wb-split" data-workbench={wb.key} data-split={on ? "on" : "off"} data-primary-side={side}>
      {possible ? (
        <div className="wb-split-bar" role="toolbar" aria-label={`${name} layout`}>
          <Button size="sm" kind="ghost" className="wb-split-toggle" ariaPressed={on}
            title={on ? "Show this screen alone, full width" : `Show ${tabLabel(secondaryTab)} beside this screen`}
            onClick={() => setPrefs((p) => withSplitOn(p, wb.key, !on))}>
            Side by side
          </Button>
        </div>
      ) : null}
      <div className="wb-panes">
        {slot("left")}
        {slot("right")}
      </div>
    </div>
  );
}

const NOOP = () => {};

/**
 * One pane's scope: the PaneContext PageHeader reads, and the AppContext its page reads — the shell's own for the
 * routed (primary) page; for the second pane the same with `view` set to its screen and no focus / filter, since the
 * URL's focus and filter address the routed screen (a second page consuming them would steal them).
 */
function PaneScope({ role, view, side, children }: { role: PaneValue["role"]; view: string; side: PaneSide; children: ReactNode }) {
  const ctx = useApp();
  const pane = useMemo<PaneValue>(() => ({ role, view, side }), [role, view, side]);
  const value = useMemo<AppCtx>(
    () => (role === "primary" ? ctx : { ...ctx, view, focus: undefined, filter: undefined, consumeFocus: NOOP, setFilter: NOOP }),
    [ctx, role, view]);
  return (
    <PaneContext.Provider value={pane}>
      <AppContext.Provider value={value}>{children}</AppContext.Provider>
    </PaneContext.Provider>
  );
}

/** True while the viewport is at least `px` wide (a matchMedia listener; false where there is no window). */
function useMinViewport(px: number): boolean {
  const query = `(min-width: ${px}px)`;
  const [ok, setOk] = useState(() => {
    try { return window.matchMedia(query).matches; } catch { return false; }
  });
  useEffect(() => {
    let mql: MediaQueryList;
    try { mql = window.matchMedia(query); } catch { return undefined; }
    const sync = () => setOk(mql.matches);
    sync();
    mql.addEventListener("change", sync);
    return () => mql.removeEventListener("change", sync);
  }, [query]);
  return ok;
}

/** The element's width in px, measured before paint and on every resize (null until measured). */
function useElementWidth(ref: RefObject<HTMLElement>): number | null {
  const [w, setW] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const measure = () => setW(el.clientWidth);
    measure();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure);
      return () => window.removeEventListener("resize", measure);
    }
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return w;
}
