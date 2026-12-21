// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export function go() {
  nav("deals", undefined, { filter: "all" });
  nav("risklab", ref);
  nav("risklab", "HX-2026-0001");
  const doc = 'nav("deals", "all") is the wrong form';
}
export function go2(ref: string) {
  nav("risklab", `${ref}`);
  nav("risklab", ref + ":x");
  nav("risklab", `HX-${n}`);
}
