// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <input type="date" /> {/* @fire */}
    <input type={"month"} /> {/* @fire */}
    <input type='datetime-local' /> {/* @fire */}
  </div>
);
