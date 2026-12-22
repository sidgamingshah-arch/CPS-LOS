// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// approved via UI, in a comment
type Body = { note: "ok" | "no" }; // a type, not a payload
export const b = { note: noteText };
export const c = { note: "Waived: collateral topped up" };
export const d = { name: "drawAmount", label: "Amount", required: true };
export const e = { lienMarked: ticked };
export const f = { name: "comment", initial: "" };
export const fields = [{ name: "amount", label: "Amount" }, { name: "note", initial: "" }];
