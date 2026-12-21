// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// <GovFlow ai="x" /> in a comment is not an element
export const A = () => (
  <div>
    <GovFlow lane="det" ai="Engine" human="Analyst" />
    <GovFlow modelDrafted={r.modelDrafted} ai="Drafts" human="Confirms" />
    <GovFlow lane={laneOf(r)} ai="Drafts" human="Confirms" />
  </div>
);
const s = "<GovFlow />";
