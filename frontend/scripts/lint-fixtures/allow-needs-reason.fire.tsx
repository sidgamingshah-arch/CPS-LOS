// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    {/* ui-contract: allow raw-table */}
    <table />
  </div>
);
// ui-contract: allow no-raw-select
// ui-contract-allow no-raw-json
