// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
const sample = "<AiBadge label=\"AI\" />"; // a string, not a mark
export const A = () => (
  <div>
    {/* ui-contract: allow ai-badge — the model drafted this card's summary */}
    <AiBadge label="AI" />
    <ProvenanceBadge modelDrafted={run.modelDrafted} />
    <GovFlow lane="det" ai="Engine" human="Analyst" />
    <GovSplit lane={x.lane === "ai" ? "det" : "human"} modelDrafted={x.modelDrafted} />
    <lane-chip lane="ai" />
    {/* ui-contract: allow ai-badge — a multi-line tag: the allow on its first line covers the attribute */}
    <Card
      lane="ai"
    />
  </div>
);
