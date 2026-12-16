/**
 * pane-context.ts — which pane of a split-pane workbench the current page renders in (docs/WORKBENCH-IA-PLAN.md W4;
 * workbench-split.tsx). A no-JSX module with only a type import, so ui.tsx's PageHeader can read it without an import
 * cycle (the pattern of case-frame-context.ts).
 *
 * The value is null on every screen that is not on a split side, and PageHeader then renders exactly as before. On a
 * split side (whether side by side is on or off):
 *   - "primary"   the routed screen (the URL's tab): its normal PageHeader, the ONE `.page-header` on screen, with
 *                 the deal / counterparty context bar and, when framed, its stage's tabs — unchanged;
 *   - "secondary" the tab the reader picked for the other pane: a COMPACT pane header (`header.pane-header
 *                 [data-pane="secondary"]` — its title and its own actions, no context bar, no purpose, no stage
 *                 tabs, no h1), since the primary already shows the deal.
 */
import { createContext, useContext } from "react";
import type { PaneSide } from "./workbenches";

export type PaneValue = {
  /** "primary" = the routed screen; "secondary" = the other pane's tab (localStorage only, never the URL). */
  role: "primary" | "secondary";
  /** The screen key the pane renders (for the primary, the routed view). */
  view: string;
  /** The side the pane sits on. */
  side: PaneSide;
};

export const PaneContext = createContext<PaneValue | null>(null);

/** The pane the current page renders in, or null when it is not in a split-pane workbench. */
export function usePane(): PaneValue | null {
  return useContext(PaneContext);
}
