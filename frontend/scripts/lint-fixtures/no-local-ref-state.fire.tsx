// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export function A() {
  const [a] = useState(ctx.ref); // @fire
  const [b] = useState(() => ctxRef); // @fire
  const { ref: deal } = useApp();
  const [c] = useState(deal); // @fire
  const app = useApp();
  const [d] = React.useState<string>(app.ref ?? ""); // @fire
  return null;
}
