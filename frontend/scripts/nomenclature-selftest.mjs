#!/usr/bin/env node
/**
 * NOMENCLATURE rule selftest (pure, no browser): the cases the helix-common `Nomenclature.Rules` follows too.
 * Imports src/nomenclature-rules.ts directly (node strips its types).
 */
import { applyNomenclature, compileNomenclature } from "../src/nomenclature-rules.ts";

let pass = 0, fail = 0;
const eq = (name, got, want) => {
  if (got === want) { pass++; } else { fail++; console.log(`  FAIL  ${name}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`); }
};
const rec = (payload) => ({ payload });
const r = compileNomenclature([
  rec({ term: "Counterparty", label: "Customer", termPlural: "Counterparties", labelPlural: "Customers" }),
  rec({ term: "Facility amount", label: "Limit amount" }),
  rec({ term: "Facility", label: "Credit line" }),
  rec({ term: "Tenor (months)", label: "Term (months)" }),
  rec({ term: "GSTIN", label: "GST number" }),
  rec({ term: "Owner", label: "Holder", active: false }),
]);
eq("exact label", applyNomenclature(r, "Counterparty"), "Customer");
eq("plural", applyNomenclature(r, "Counterparties"), "Customers");
eq("inside a longer label", applyNomenclature(r, "Counterparty name"), "Customer name");
eq("lower-case occurrence", applyNomenclature(r, "Select a counterparty"), "Select a customer");
eq("ALL CAPS occurrence", applyNomenclature(r, "COUNTERPARTY"), "CUSTOMER");
eq("never inside a longer word", applyNomenclature(r, "Counterpartyship"), "Counterpartyship");
eq("longest term first", applyNomenclature(r, "Facility amount"), "Limit amount");
eq("the shorter term still applies alone", applyNomenclature(r, "Facility type"), "Credit line type");
eq("each occurrence renamed once (no chain)", applyNomenclature(r, "Facility / Facility amount"), "Credit line / Limit amount");
eq("a term with punctuation", applyNomenclature(r, "Tenor (months)"), "Term (months)");
eq("an acronym label keeps its capitals on a lower-case hit", applyNomenclature(compileNomenclature([rec({ term: "tax id", label: "GSTIN" })]), "the tax id"), "the GSTIN");
eq("a retired rename (active:false) is ignored", applyNomenclature(r, "Owner"), "Owner");
eq("no dictionary: unchanged", applyNomenclature(compileNomenclature([]), "Counterparty"), "Counterparty");
eq("blank text", applyNomenclature(r, ""), "");
console.log(`nomenclature selftest: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
