/**
 * hub-layout — the one layout every stage hub summary uses (docs/NAV-REDESIGN.md §2.6, "a case screen reads in
 * three lines"): the stage's headline figures as tiles (each opens the screen that owns it), one strip with the
 * stage's status in plain words beside the Case readiness ticks, and the stage's full record — every figure, basis
 * and source the summary quoted before — behind one fold.
 *
 * Presentational only: the figures come from the summary that renders it (each quoted from the case state), the
 * readiness from StageHub. It never writes (lint nba-no-write): its only controls are links.
 */
import type { ReactNode } from "react";
import { canOpen, useApp, type NavOpts } from "../app-context";
import { Stat, StatGrid } from "../ui";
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

export function HubLayout({ stage, tiles, status, readiness, detailsLabel, children }: {
  stage: string; tiles: HubTile[]; status: ReactNode; readiness?: ReactNode; detailsLabel: string; children: ReactNode;
}) {
  const ctx = useApp();
  return (
    <div className="hub-body" data-hub-body={stage}>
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
      <div className={`hub-strip${readiness ? "" : " hub-strip-one"}`}>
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
      </div>
      <details className="hub-details">
        <summary>{detailsLabel}</summary>
        <div className="hub-details-body">{children}</div>
      </details>
    </div>
  );
}
