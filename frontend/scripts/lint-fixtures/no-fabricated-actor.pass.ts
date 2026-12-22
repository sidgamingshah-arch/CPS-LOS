// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
// "credit.officer" in a comment
export const role = "cro"; // an undotted role name, not a persona
export const hint = "ask the credit.officer to sign"; // a sentence, not the literal
export const actor = ctx.actor;
