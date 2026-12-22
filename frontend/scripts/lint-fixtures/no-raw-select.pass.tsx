// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// a raw <select> in a comment
const html = "<select><option>x</option></select>";
export const A = () => <Select value={v} options={opts} onChange={set} />;
