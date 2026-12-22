// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export function A() {
  const [a] = useState(ctx.refresh);
  const [b] = useState("");
  const { ref } = useDeal();
  const [c] = useState(ref);
  const [d] = useState(ctx.refs ? 1 : 0);
  return null;
}
