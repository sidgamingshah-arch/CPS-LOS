// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export function f() {
  window.confirm("Delete?"); // @fire
  alert("Saved"); // @fire
  window.prompt("Name?"); // @fire
  confirm("Sure?"); // @fire
}
