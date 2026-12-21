// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <AiBadge label="AI" /> {/* @fire */}
    <GovSplit lane="ai" laneLabel="Model" /> {/* @fire */}
    <GovSplit advisoryLane={m ? "ai" : "det"} /> {/* @fire */}
    <ProvenanceBadge modelDrafted={true} /> {/* @fire */}
    <ProvenanceBadge modelDrafted /> {/* @fire */}
    <Card
      lane="ai" // @fire
    />
  </div>
);
