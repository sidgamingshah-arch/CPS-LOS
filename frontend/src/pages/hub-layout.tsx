/**
 * hub-layout — the one layout every stage summary uses (docs/NAV-REDESIGN.md §2.6, "a case screen reads in three
 * lines"): the stage's headline figures as tiles (each opens the screen that owns it), one strip with the stage's
 * status in plain words beside the Case readiness ticks, and the stage's full record — every figure, basis and source
 * the summary quoted before — behind one fold.
 *
 * Two variants (docs/WORKBENCH-IA-PLAN.md W2: the stage hubs are retired and their content is the case frame's stage
 * summary strip, pages/hub-strip.tsx). The variant is read from HubStripContext, so the five stage summaries
 * (pages/hub-<stage>.tsx) render unchanged in either:
 *  - the STRIP, collapsed (the default): only the status | readiness strip, one line, with the strip's toggle;
 *  - the STRIP, expanded: that line, then the tiles and the full record fold beneath it;
 *  - the page variant (no context): the tiles, the strip and the fold, as the hub page had them.
 *
 * Presentational only: the figures come from the summary that renders it (each quoted from the case state), the
 * readiness from the strip. It never writes (lint nba-no-write): its only controls are links and the strip's toggle.
 */
import { createContext, useContext, type ReactNode } from "react";
import { canOpen, useApp, type NavOpts } from "../app-context";
import { Fold, Stat, StatGrid } from "../ui";
import "./hub-layout.css";

export type HubTile = {
  key: string;
  label: string;
  /** The headline figure, or a status word (`word`). */
  value: ReactNode;
  /** The value is a word ("Confirmed", "Sanctioned"), shown at word size rather than figure size. */
  word?: boolean;
  /** One line under the value: its basis or its state. */
  note?: string;
  tone?: "ok" | "warn" | "bad";
  /** The screen that owns the figure; the tile opens it when the viewer can. */
  to?: string;
  opts?: NavOpts;
};

/**
 * The stage summary strip's variant (pages/hub-strip.tsx): whether it is expanded, and its expand / collapse control,
 * which the layout places at the end of the status | readiness line. Null outside the strip (the page variant).
 */
export type HubStripMode = { expanded: boolean; toggle: ReactNode };
export const HubStripContext = createContext<HubStripMode | null>(null);

export function HubLayout({ stage, tiles, status, readiness, detailsLabel, children }: {
  stage: string; tiles: HubTile[]; status: ReactNode; readiness?: ReactNode; detailsLabel: string; children: ReactNode;
}) {
  const ctx = useApp();
  const strip = useContext(HubStripContext);
  const collapsed = !!strip && !strip.expanded;
  const line = (
    <div className={`hub-strip${readiness ? "" : " hub-strip-one"}${strip ? " hub-strip-toggled" : ""}`}>
      <div className="hub-strip-cell">
        <div className="hub-strip-k">Status</div>
        <div className="hub-plain" data-hub-plain="">{status}</div>
      </div>
      {readiness && (
        <div className="hub-strip-cell">
          <div className="hub-strip-k">Case readiness</div>
          {readiness}
        </div>
      )}
      {strip && <div className="hub-strip-cell hub-strip-control">{strip.toggle}</div>}
    </div>
  );
  // Collapsed: the one line, nothing else — the tiles and the record are one click away. Expanded, the line stays
  // first (its toggle does not move under the pointer) and the tiles and the record open beneath it.
  if (collapsed) return <div className="hub-body hub-body-strip" data-hub-body={stage} data-strip="collapsed">{line}</div>;
  return (
    <div className={`hub-body${strip ? " hub-body-strip" : ""}`} data-hub-body={stage} data-strip={strip ? "expanded" : undefined}>
      {strip && line}
      {tiles.length > 0 && (
        <StatGrid>
          {tiles.map((t) => {
            const open = t.to && canOpen(t.to, ctx) ? () => ctx.nav(t.to!, undefined, t.opts) : undefined;
            return (
              <Stat key={t.key} label={t.label} value={t.word ? <span className="stat-word">{t.value}</span> : t.value}
                delta={t.note} tone={t.tone} onClick={open} title={open ? `Open ${t.label.toLowerCase()} on its screen` : undefined} />
            );
          })}
        </StatGrid>
      )}
      {!strip && line}
      <Fold label={detailsLabel} className="hub-details">{children}</Fold>
    </div>
  );
}
