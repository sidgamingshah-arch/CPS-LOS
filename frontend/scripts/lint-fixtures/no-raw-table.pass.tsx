// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// a <table> in a comment
const open = cls ? `<table class="${cls}">` : "<table>"; // print-window HTML strings
export const A = () => (
  <div>
    <DataTable rows={rows} columns={cols} />
    {/* ui-contract: allow raw-table — a matrix editor inside TableScroll */}
    <table><tbody /></table>
  </div>
);
