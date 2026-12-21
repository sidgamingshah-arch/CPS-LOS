// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <Badge kind="ai">Draft</Badge> {/* @fire */}
    <Button kind={draft ? "ghost" : "ai"}>Save</Button> {/* @fire */}
    <GateButton kind={"ai"}>Go</GateButton> {/* @fire */}
    <span className="x" title={`var(--ai)`} /> {/* @fire */}
  </div>
);
export const tint = { background: "var(--ai-soft)" }; // @fire
