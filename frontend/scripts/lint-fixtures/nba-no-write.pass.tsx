// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// useAction( and "POST" in a comment
export function Next() {
  const label = "POST is never sent from here";
  const v = useMemo(() => read(ctx.ref), [a, ctx.actor, b]);
  return <NavLink to="spreading" kind="action">Open spreading</NavLink>;
}
