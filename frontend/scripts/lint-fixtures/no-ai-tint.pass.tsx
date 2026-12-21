// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// <Badge kind="ai"> in a comment, and var(--ai) here, are not marks
export const A = () => (
  <div>
    <Badge kind={x.kind === "ai" ? "info" : "ok"}>Kind</Badge>
    <ProvenanceBadge modelDrafted={run.modelDrafted} />
    <p>The AI lane colour is var(--ai), shown here as text.</p>
    <Badge kind="info">Plain</Badge>
    <Chip kind="ai" />
  </div>
);
