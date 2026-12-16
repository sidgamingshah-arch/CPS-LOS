/**
 * case-frame-context.ts — whether the current page is inside the case frame, and the case it frames
 * (docs/CASE-NAV-PLAN.md §2.3, §6.1). A no-JSX module with only a type import of case-state, so ui.tsx can
 * read it (frame-aware DealContextBar / CounterpartyContextBar / RequireDeal) without an import cycle.
 *
 * The value is null outside a frame — module navigation, an unframed screen, a counterparty screen showing
 * another counterparty, NotFound and the portal — and every frame-aware primitive then renders exactly as
 * it did before the case navigator.
 */
import { createContext, useContext, type ReactNode } from "react";
import type { StageKey } from "./case-stages";
import type { CaseStateResult } from "./case-state";

export type CaseFrameValue = {
  /** The case's deal reference (ctx.ref). */
  ref: string;
  /** The stage the frame shows (stageOf(view); the case-wide workspace keeps the last framed stage). */
  stage: StageKey;
  /** The routed screen inside the frame (ctx.view). */
  view: string;
  /** The shell's single case state (null only in a test harness). */
  state: CaseStateResult | null;
};

export const CaseFrameContext = createContext<CaseFrameValue | null>(null);

/** The frame the current page renders in, or null when it is not framed. */
export function useCaseFrame(): CaseFrameValue | null {
  return useContext(CaseFrameContext);
}

/**
 * The stage's screen tabs of the framed page (case-frame.tsx StageTabs), handed to the page's own PageHeader so the
 * title and its stage's screens share one row. Null outside a frame: an unframed PageHeader renders as before.
 */
export const CaseTabsContext = createContext<ReactNode>(null);

/** The framed page's stage tabs, or null. */
export function useCaseTabs(): ReactNode {
  return useContext(CaseTabsContext);
}
