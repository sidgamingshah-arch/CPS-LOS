// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <PageHeader title="X" actions={<><Button>One</Button><GateButton>Two</GateButton><Button kind={k}>Three</Button></>} /> // @fire
);
export const B = () => (
  <PageHeader title="Y" actions={<><Button kind={c ? "ghost" : undefined}>One</Button><Button kind={c ? "subtle" : null}>Two</Button><Button kind={c ? "ghost" : k}>Three</Button></>} /> // @fire
);
