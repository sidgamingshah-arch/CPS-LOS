// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export function Next() {
  const act = useAction(); // @fire
  const ask = useConfirm(); // @fire
  const { actor } = useApp();
  post(url, "POST"); // @fire
  record(ctx.actor); // @fire
  record(actor); // @fire
  return <GateButton onClick={go}>Act</GateButton>; // @fire
}
