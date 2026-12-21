// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    {/* ui-contract: allow raw-table — a matrix editor inside TableScroll */}
    <table />
  </div>
);
export const s = "ui-contract: allow raw-table"; // a string, not an allow comment
export const t = JSON.stringify(x); // ui-contract-allow no-raw-json: the labelled download's own text
