// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
const note = "never use dangerouslySetInnerHTML or srcDoc= here";
export const A = () => <DocumentFrame html={h} />;
