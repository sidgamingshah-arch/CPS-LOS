// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
const S = { box: { color: "#fff" }, plain: { padding: 4 } };
// style={{ color: "#fff" }} in a comment
export const A = () => (
  <div>
    <div style={{ width: w, padding: 4 }} />
    <div style={S.plain} />
    <div className="muted" title="#fff is a hex" />
    <div style={c ? { padding: 2 } : undefined} />
  </div>
);
