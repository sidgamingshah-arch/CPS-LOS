/**
 * A labelled readout list on ValueView's own grid (the shared §8A `.vv-kv` styles): label beside
 * value on a wide screen, label above value at phone width, and a "block" row (a table, a long list,
 * a nested section) spanning the full width under its label instead of being squeezed into the value
 * column. For readouts whose labels are long or whose values hold tables, where KeyValue's two fixed
 * columns starve the value at 390 px.
 */
import React, { type ReactNode } from "react";

/** [label, value] or [label, value, block] — `block` drops the value under its label, full width. */
export type ReadoutItem = [ReactNode, ReactNode] | [ReactNode, ReactNode, boolean];

export function Readout({ items, keyPrefix = "ro" }: { items: ReadoutItem[]; keyPrefix?: string }) {
  if (items.length === 0) return null;
  return (
    <div className="vv-kv">
      {items.map(([k, v, block], i) => (
        <React.Fragment key={`${keyPrefix}-${i}`}>
          <div className={`vv-k${block ? " vv-k-block" : ""}`}>{k}</div>
          <div className={`vv-v${block ? " vv-v-block" : ""}`}>{v}</div>
        </React.Fragment>
      ))}
    </div>
  );
}
