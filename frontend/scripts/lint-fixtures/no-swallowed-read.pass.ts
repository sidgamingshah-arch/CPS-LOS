// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export async function load() {
  await read().catch((e) => setErr(e));
  await read().catch(() => { notify("The read failed"); });
  await read().catch(() => null); // ui-contract: allow optional-read — DegradedNotice renders the absence
  const doc = "read().catch(() => null) is what not to write";
  await read().catch(() => fallback);
}
