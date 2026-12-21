// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <GovSplit modelDrafted={x.modelDrafted} left={a} right={b} />
    <GovSplit advisoryLane="det" left={a} right={b} />
    {/* <GovSplit left={a} /> in a comment */}
  </div>
);
