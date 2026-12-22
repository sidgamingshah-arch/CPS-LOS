// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <PageHeader title="X" actions={<><Button>One</Button><Button>Two</Button><Button kind="ghost">Three</Button><Button kind={c ? "ghost" : "subtle"}>Four</Button></>} />
);
export const B = () => <Card actions={<><Button>One</Button><Button>Two</Button><Button>Three</Button></>} />;
