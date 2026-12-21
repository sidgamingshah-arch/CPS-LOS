// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <Button kind="primary">Save</Button> {/* @fire */}
    <GateButton kind={c ? "primary" : "ghost"}>Go</GateButton> {/* @fire */}
  </div>
);
