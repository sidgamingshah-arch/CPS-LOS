// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export default function Page() {
  return (
    <div>
      <PageHeader title="One" />
      <PageHeader title="Two" /> {/* @fire */}
    </div>
  );
}
