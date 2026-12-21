// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <Badge kind="bad">Failed</Badge>
    <Badge kind={s === "err" ? "bad" : "ok"}>State</Badge>
    <Notice kind="err">Refused</Notice>
    {/* <Badge kind="err"> in a comment */}
  </div>
);
