/**
 * The NOMENCLATURE rule, dependency-free (the selftest imports it directly; `nomenclature.ts` holds the state and
 * the React hook). Identical to helix-common `Nomenclature.Rules`: whole phrase, case-insensitive, never inside a
 * longer word, longest term first, each occurrence once, in the occurrence's case; `active: false` is ignored.
 */
export type Rules = { re: RegExp; byTerm: Map<string, string> };

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Compile NOMENCLATURE records into one rule (pure; exported for the selftest). */
export function compileNomenclature(records: any[]): Rules | null {
  const byTerm = new Map<string, string>();
  const put = (term: unknown, label: unknown) => {
    const t = term == null ? "" : String(term).trim();
    const l = label == null ? "" : String(label).trim();
    if (t && l && !byTerm.has(t.toLowerCase())) byTerm.set(t.toLowerCase(), l);
  };
  for (const rec of records || []) {
    const p = rec?.payload;
    if (!p || p.active === false) continue;
    put(p.term, p.label);
    put(p.termPlural, p.labelPlural);
  }
  if (byTerm.size === 0) return null;
  const terms = [...byTerm.keys()].sort((a, b) => b.length - a.length);
  const re = new RegExp(`(?<![\\p{L}\\p{N}])(?:${terms.map(escapeRe).join("|")})(?![\\p{L}\\p{N}])`, "giu");
  return { re, byTerm };
}

function caseLike(hit: string, label: string): string {
  if (/\p{L}/u.test(hit) && hit.length > 1 && hit === hit.toUpperCase()) return label.toUpperCase();
  const first = hit[0];
  if (!/\p{L}/u.test(first)) return label;
  if (first === first.toUpperCase() && first !== first.toLowerCase()) return label[0].toUpperCase() + label.slice(1);
  const acronym = label.length > 1 && label[0] === label[0].toUpperCase() && label[1] === label[1].toUpperCase()
    && /\p{L}/u.test(label[1]);
  return acronym ? label : label[0].toLowerCase() + label.slice(1);
}

/** Apply a compiled rule to a text (pure; exported for the selftest). */
export function applyNomenclature(r: Rules | null, text: string): string {
  if (!r || !text) return text;
  r.re.lastIndex = 0;
  return text.replace(r.re, (hit) => {
    const label = r.byTerm.get(hit.toLowerCase());
    return label == null ? hit : caseLike(hit, label);
  });
}

