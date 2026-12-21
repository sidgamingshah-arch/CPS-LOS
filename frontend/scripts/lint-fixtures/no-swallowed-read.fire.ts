// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export async function load() {
  await read().catch(() => null); // @fire
  await read().catch(() => []); // @fire
  await read().catch(() => ({})); // @fire
  await read().catch(() => {}); // @fire
  await read().catch((e) => undefined); // @fire
  await read().catch(() => [] as Row[]); // @fire
  await read().catch(e => null); // @fire
  await read().catch(() => ""); // @fire
  await read()
    .catch(() => false); // @fire
}
