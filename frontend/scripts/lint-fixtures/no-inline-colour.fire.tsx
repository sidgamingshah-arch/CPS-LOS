// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
const S = { box: { color: "#fff" }, plain: { padding: 4 } };
const T = { background: "rgb(1, 2, 3)" };
export const A = () => (
  <div>
    <div style={{ color: "#123456" }} /> {/* @fire */}
    <div style={{ ...T, padding: 2 }} /> {/* @fire */}
    <div style={S.box} /> {/* @fire */}
    <div style={c ? T : undefined} /> {/* @fire */}
    <div style={c ? { borderColor: "hsl(0 0% 0%)" } : undefined} /> {/* @fire */}
    <div style={{ width: `calc(${w}px - var(--gutter))` }} /> {/* @fire */}
    <div style={{ color: rgb(1, 2, 3) }} /> {/* @fire */}
  </div>
);
