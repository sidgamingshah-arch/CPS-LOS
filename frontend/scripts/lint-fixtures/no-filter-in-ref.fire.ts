// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export function go() {
  nav("deals", "all"); // @fire
  ctx.nav("limits", "status:OPEN"); // @fire
  nav("deals", `all:${x}`); // @fire
  nav("deals", `status:${x}`); // @fire
  nav("deals", "status:" + x); // @fire
  nav("deals", ("all") as string); // @fire
}
