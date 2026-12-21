// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
const field = { name: "asOf", type: "date" }; // a confirm-field spec renders DatePicker
const html = '<input type="date">';
export const A = () => (
  <div>
    <input type="text" />
    <DatePicker value={d} onChange={setD} />
  </div>
);
