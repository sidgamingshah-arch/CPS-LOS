// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <GovFlow ai="Extracts" human="Confirms" /> {/* @fire */}
    <GovFlow lane="deterministic" ai="Engine" human="Analyst" /> {/* @fire */}
    <GovFlow ai={<Chip lane="det" />} human="Confirms" /> {/* @fire */}
  </div>
);
