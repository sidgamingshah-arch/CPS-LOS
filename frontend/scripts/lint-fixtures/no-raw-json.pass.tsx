// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export async function save() {
  await fetch(u, { method: "PUT", body: JSON.stringify(b) });
  localStorage.setItem("k", JSON.stringify(v));
  const cacheKey = JSON.stringify(q);
  return JSON.stringify(a) === JSON.stringify(b);
}
export const A = () => (
  <div>
    <pre>{draft}</pre>
    <pre>{x.preview.join("\n")}</pre>
    <pre>{letterText ?? ""}</pre>
    <pre>Literal text</pre>
    <pre><code className={cls}>{text}</code></pre>
    {/* ui-contract-allow no-raw-json: the raw-JSON editor tab's own text */}
    <p>{JSON.stringify(x)}</p>
  </div>
);
const doc = "JSON.stringify(x) on screen is the defect";
