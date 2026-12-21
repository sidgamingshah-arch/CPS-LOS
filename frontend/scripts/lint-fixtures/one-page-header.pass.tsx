// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
const doc = "<PageHeader title=\"a string\" />";
// <PageHeader /> in a comment
export default function Page() {
  return <PageHeader title="One" />;
}
