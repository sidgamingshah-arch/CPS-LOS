// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// style={{ padding: 4 }} in a comment is not an inline style
const html = '<div style={{ padding: 4 }}>';
export const A = () => <div className="pad" />;
