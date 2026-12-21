// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// window.confirm("in a comment") and alert( in prose are not calls
export function f(ask: { confirm(x: string): void }) {
  const s = "never call window.alert(x) here"; // a string, not a call
  ask.confirm("a method on an object");
  return `prompt(${s})`;
}
export function g() {
  const confirm = useConfirm(); // a file that binds confirm calls its own
  return confirm({ title: "Delete the draft?" });
}
export const h = (confirm: (m: string) => void) => confirm("a parameter in scope");
export function k() {
  for (const confirm of handlers) confirm("a for-of binding in scope");
}
