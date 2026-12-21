// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <Badge kind="err">Failed</Badge> {/* @fire */}
    <StatusChip kind={"err"} /> {/* @fire */}
    <Badge kind={bad ? "err" : "ok"}>State</Badge> {/* @fire */}
    <Badge onClick={() => open()} kind="err">Open</Badge> {/* @fire */}
  </div>
);
