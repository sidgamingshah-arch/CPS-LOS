#!/usr/bin/env node
/**
 * U3 lane e — the Data connectors registry's Wire mapping column, STACK-FREE: a private Vite dev server on an
 * OS-assigned port (stackfree_common.mjs); the real column is rendered with react-dom/server from fake provider views.
 * Nothing reaches a Helix service.
 *
 *   W. The cell and its export value (the CSV / Excel read `value`) for a provider with no wireMapping key (the
 *      canonical contract), a shipped code, and a stored blank "" (a mapping this release does not ship — never shown
 *      as canonical). No raw JSON in the markup.
 *
 *   node e2e/stackfree_data_connectors.mjs
 */
import { startVite, reporter } from "./stackfree_common.mjs";

const R = reporter("stack-free data connectors suite");
const vite = await startVite();

try {
  const { renderToStaticMarkup } = await import("react-dom/server");
  const page = await vite.server.ssrLoadModule("/src/pages/DataConnectors.tsx");
  const col = page.wireMappingCol;
  const cell = (p) => renderToStaticMarkup(col.render(p));
  const canonical = { providerCode: "STUB_MCA" };
  const shipped = { providerCode: "REF_MCA_WIRE", wireMapping: "SYNTH_REGISTRY_WIRE_1" };
  const blank = { providerCode: "WIRE_BLANK", wireMapping: "" };
  const spaces = { providerCode: "WIRE_SPACES", wireMapping: "   " };
  const BLANK = "(blank) — not a shipped mapping";

  R.section("W. the Wire mapping column");
  R.check("no wireMapping key: the cell and the export read Canonical contract",
    />Canonical contract</.test(cell(canonical)) && col.value(canonical) === "Canonical contract", cell(canonical));
  R.check("a shipped code: the cell and the export read the code (mono)",
    /class="mono small">SYNTH_REGISTRY_WIRE_1</.test(cell(shipped)) && col.value(shipped) === "SYNTH_REGISTRY_WIRE_1", cell(shipped));
  R.check("a stored blank \"\": the cell and the export read the blank label, never Canonical contract",
    cell(blank).includes(BLANK) && !/Canonical contract/.test(cell(blank)) && col.value(blank) === BLANK, cell(blank));
  R.check("whitespace only reads the same blank label", cell(spaces).includes(BLANK) && col.value(spaces) === BLANK, cell(spaces));
  R.check("wireLabel is the one rule: absent / null → Canonical contract, \"\" → blank label, a code → itself",
    page.wireLabel(undefined) === "Canonical contract" && page.wireLabel(null) === "Canonical contract"
      && page.wireLabel("") === BLANK && page.wireLabel("X_WIRE") === "X_WIRE");
  const all = [cell(canonical), cell(shipped), cell(blank), cell(spaces)];
  R.check("no markup carries a raw JSON object or [object Object]",
    !all.some((m) => /\{\s*&quot;|\{"[a-zA-Z]+":|\[object Object\]/.test(m)));
} catch (e) {
  R.check(`suite ran to the end (${e?.name})`, false, e?.stack || String(e));
} finally {
  await vite.close();
}
process.exit(R.done(6) ? 0 : 1);
