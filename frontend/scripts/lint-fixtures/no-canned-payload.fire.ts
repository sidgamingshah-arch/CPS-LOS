// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const a = "approved via UI"; // @fire
export const b = { note: "ok" }; // @fire
export const c = { lienMarked: true }; // @fire
export const d = { name: "drawAmount", label: "Amount", initial: "100" }; // @fire
export const e = `released from UI by ${who}`; // @fire
export const f = { reason: "done" as const }; // @fire
export const g = { name: "amount", label: "Amount", opts: { initial: 5 } }; // @fire
