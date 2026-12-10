/**
 * workbench-tabs.tsx — the workbench tab strip (docs/WORKBENCH-IA-PLAN.md §5; workbenches.ts).
 *
 *   nav.wb-tabs[data-workbench][aria-label="<Workbench> screens"]
 *     span.wb-tabs-title                         the workbench's name, in the bank's nomenclature
 *     .wb-tabs-row > a.wb-tab[data-tab][aria-current]   one per tab the reader can open
 *
 * A tab is an existing screen: its link is that screen's canonical route and its click is ctx.nav(key), exactly
 * as a sidebar click — the active deal is kept, a counterparty-scoped tab shows the active counterparty in its
 * href the way the URL will after the click. A tab the reader cannot open (app-context canOpen: the wholly-AI
 * gate plus isNavItemInScope on the screen's own scopeGroup) is ABSENT, never shown disabled. The strip is not a
 * page header: it has no `.page-header` and no `h1`, so the routed page keeps its own single PageHeader.
 *
 * App renders it in module navigation only, above the routed page, in a slot of its own beside the always-mounted
 * case-frame wrapper (App.tsx renderView), so showing or hiding it never remounts the page. Case navigation does
 * not render it: the case frame owns that mode. `workbench` names a workbench explicitly (a case-mode caller
 * rendering one workbench's tabs); by default the view's own workbench is used.
 */
import { buildHash, canOpen, useApp } from "./app-context";
import { term, useNomenclature } from "./nomenclature";
import { screenMeta, workbenchMeta, workbenchOf, workbenchTabs, type WorkbenchTab } from "./screens";

/** A tab's label before nomenclature: its own (`Quick price`, `Deal file`, …), else its screen's registry label. */
export function workbenchTabLabel(tab: WorkbenchTab): string {
  return tab.label ?? screenMeta(tab.key)?.label ?? tab.key;
}

/** The reader's canOpen for a screen key, from the app context (the same rule the sidebar and the palette apply). */
export function useScreenCanOpen(): (key: string) => boolean {
  const { aiEnabled, workspace } = useApp();
  return (key: string) => canOpen(key, { aiEnabled, workspace });
}

export default function WorkbenchTabs({ view, workbench }: { view: string; workbench?: string }) {
  const ctx = useApp();
  useNomenclature();   // re-render when an approved rename arrives
  const can = useScreenCanOpen();
  const wb = (workbench ? workbenchMeta(workbench) : undefined) ?? workbenchOf(view);
  if (!wb) return null;
  const tabs = workbenchTabs(wb, can);
  // A lone tab is noise: the page's own header already names the screen, so the strip shows only when there is a choice.
  if (tabs.length < 2) return null;
  const name = term(wb.label);
  return (
    <nav className="wb-tabs" data-workbench={wb.key} aria-label={`${name} screens`}>
      <span className="wb-tabs-title">{name}</span>
      <div className="wb-tabs-row">
        {tabs.map((t) => {
          const current = t.key === view;
          const cp = screenMeta(t.key)?.context === "counterparty" ? ctx.cp : undefined;
          return (
            <a key={t.key} className={`wb-tab${current ? " current" : ""}`} data-tab={t.key} aria-current={current ? "page" : undefined}
              href={buildHash(t.key, ctx.ref, { cp })}
              onClick={(e) => {
                if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                ctx.nav(t.key);
              }}>
              {term(workbenchTabLabel(t))}
            </a>
          );
        })}
      </div>
    </nav>
  );
}
