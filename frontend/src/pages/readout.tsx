/**
 * A labelled readout list on ValueView's own grid (the shared §8A `.vv-kv` styles): label beside
 * value on a wide screen, label above value at phone width, and a "block" row (a long list, a
 * sentence) spanning the full width under its label instead of being squeezed into the value
 * column. A "table" row leaves the grid altogether: the grid's value cells break words anywhere
 * (overflow-wrap), which would collapse a table's columns to one letter per line on a phone, so a
 * table sits in its own full-width block under its label and scrolls sideways instead.
 * For readouts whose labels are long or whose values hold tables, where KeyValue's two fixed
 * columns starve the value at 390 px.
 */
import React, { type ReactNode } from "react";

/** [label, value] or [label, value, block] — `true` drops the value under its label; "table" breaks out of the grid. */
export type ReadoutItem = [ReactNode, ReactNode] | [ReactNode, ReactNode, boolean | "table"];

export function Readout({ items, keyPrefix = "ro" }: { items: ReadoutItem[]; keyPrefix?: string }) {
  if (items.length === 0) return null;
  // consecutive grid rows share one grid; a table row is its own block, in order
  const runs: Array<{ table: boolean; rows: Array<[ReadoutItem, number]> }> = [];
  items.forEach((it, i) => {
    const table = it[2] === "table";
    const last = runs[runs.length - 1];
    if (!table && last && !last.table) last.rows.push([it, i]);
    else runs.push({ table, rows: [[it, i]] });
  });
  return (
    <div className="stack gap-6">
      {runs.map((run) => {
        const first = run.rows[0][1];
        if (run.table) {
          const [[[k, v]]] = run.rows;
          return (
            <div key={`${keyPrefix}-t${first}`}>
              <div className="small muted">{k}</div>
              {v}
            </div>
          );
        }
        return (
          <div key={`${keyPrefix}-g${first}`} className="vv-kv">
            {run.rows.map(([[k, v, block], i]) => (
              <React.Fragment key={`${keyPrefix}-${i}`}>
                <div className={`vv-k${block ? " vv-k-block" : ""}`}>{k}</div>
                <div className={`vv-v${block ? " vv-v-block" : ""}`}>{v}</div>
              </React.Fragment>
            ))}
          </div>
        );
      })}
    </div>
  );
}
