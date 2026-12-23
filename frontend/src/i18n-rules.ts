/**
 * Theme O — the UI-language rules, dependency-free (the selftest imports this file directly; `i18n.ts` holds the
 * state, the reads and the `<html>` writes).
 *
 * Languages are governed data: the `LANGUAGE` master (key = a lower-case ISO 639-1 code, payload
 * {label, nativeLabel, direction: ltr|rtl, script, default, active}). The direction is read from the record, never
 * from the code. The catalogue is the `UI_TRANSLATION` master (key `<lang>:<namespace>`, payload
 * {language, namespace, entries: {"<shipped text>": "<translation>"}, illustrative}).
 *
 * The lookup is EXACT and WHOLE-TEXT: the renamed text first (NOMENCLATURE), then the shipped text, else the renamed
 * English. A word is never substituted inside a sentence — that would produce mixed-language text. In the shipped
 * language nothing is looked up, so `term()` is byte-identical to the rename alone.
 *
 * Not the `TRANSLATION_LANGUAGE` code list (the E3 machine-translation targets): a different set, read only by the
 * document-translation pickers.
 */

export type Language = {
  code: string; label: string; nativeLabel: string; direction: "ltr" | "rtl"; script: string;
  isDefault: boolean;
};

export type Catalogue = { entries: Map<string, string>; illustrative: boolean };

/**
 * The SHIPPED language: the code's own text (helix-common `lang/ShippedLanguage`). Never looked up and never laid out
 * right to left. Not the same as the DEFAULT language, which is governed (the default-language switch) and is what a
 * person with no preference sees.
 */
export const SHIPPED_LANGUAGE = "en";

/** True when `lang` is the shipped language (pure). */
export function isShipped(lang: Pick<Language, "code"> | null | undefined): boolean {
  return !!lang && lang.code === SHIPPED_LANGUAGE;
}

const CODE = /^[a-z]{2}$/;

/** The ACTIVE languages of the LANGUAGE master's records, the default first, then by code (pure). */
export function languagesFrom(records: any[]): Language[] {
  const out: Language[] = [];
  for (const r of records || []) {
    const code = String(r?.recordKey ?? "").trim().toLowerCase();
    const p = r?.payload;
    if (!CODE.test(code) || !p || p.active === false) continue;
    if (out.some((l) => l.code === code)) continue;
    out.push({
      code,
      label: String(p.label ?? code),
      nativeLabel: String(p.nativeLabel ?? p.label ?? code),
      direction: p.direction === "rtl" ? "rtl" : "ltr",
      script: String(p.script ?? ""),
      isDefault: p.default === true,
    });
  }
  return out.sort((a, b) => (a.isDefault === b.isDefault ? a.code.localeCompare(b.code) : a.isDefault ? -1 : 1));
}

/** The default language's code (the one record saying `default: true`), else null (pure). */
export function defaultCode(langs: Language[]): string | null {
  return langs.find((l) => l.isDefault)?.code ?? null;
}

/** The catalogue of one language: every ACTIVE UI_TRANSLATION record of it merged (pure). */
export function compileCatalogue(records: any[], code: string | null): Catalogue | null {
  if (!code) return null;
  const entries = new Map<string, string>();
  let illustrative = false;
  for (const r of records || []) {
    const p = r?.payload;
    if (!p || p.active === false || String(p.language ?? "").toLowerCase() !== code) continue;
    if (p.entries && typeof p.entries === "object") {
      for (const [k, v] of Object.entries(p.entries)) {
        if (typeof v === "string" && v && !entries.has(k)) entries.set(k, v);
      }
    }
    if (p.illustrative === true) illustrative = true;
  }
  return entries.size ? { entries, illustrative } : null;
}

/**
 * The catalogue the SHOWN language is translated through (pure): none while it is the shipped language, a compiled one
 * for any other — the governed default included. Decided by `isShipped`, never by `isDefault` (week 4: after a
 * default-language switch the default is not the shipped text).
 */
export function catalogueFor(records: any[], lang: Language | null): Catalogue | null {
  return lang && !isShipped(lang) ? compileCatalogue(records, lang.code) : null;
}

/** Whether the bidi wrappers render (pure): the shown language is right to left and not the shipped one, default or not. */
export function isRtlLanguage(lang: Language | null): boolean {
  return !!lang && lang.direction === "rtl" && !isShipped(lang);
}

/** The exact whole-text lookup: the renamed text, then the shipped text, else the renamed text unchanged (pure). */
export function translate(cat: Catalogue | null, renamed: string, shipped: string): string {
  if (!cat || !renamed) return renamed;
  return cat.entries.get(renamed) ?? cat.entries.get(shipped) ?? renamed;
}

/**
 * The language to show: the first of `candidates` that is an ACTIVE language, else the default. Returns null when no
 * language is known at all (then the shell is the shipped one).
 */
export function pickLanguage(langs: Language[], candidates: Array<string | null | undefined>): Language | null {
  for (const c of candidates) {
    const code = c == null ? "" : String(c).trim().toLowerCase();
    const hit = code ? langs.find((l) => l.code === code) : undefined;
    if (hit) return hit;
  }
  const d = defaultCode(langs);
  return d ? langs.find((l) => l.code === d) ?? null : null;
}

/** The `<html>` attributes a language asks for: under rtl `lang` + `dir`; otherwise the page's own `lang`, no `dir`. */
export function htmlAttributes(lang: Language | null, initialLang: string): { lang: string; dir: string | null } {
  if (!lang || isShipped(lang)) return { lang: initialLang, dir: null };
  return { lang: lang.code, dir: lang.direction === "rtl" ? "rtl" : null };
}

/** The `dir` a native text control gets under rtl: figures and identifiers stay ltr, free text follows its content. */
export function controlDir(tag: string, type: unknown): "auto" | "ltr" | null {
  const t = String(type ?? "text").toLowerCase();
  if (tag === "textarea") return "auto";
  if (tag !== "input") return null;
  if (["number", "date", "datetime-local", "month", "time", "week", "email", "tel", "url"].includes(t)) return "ltr";
  if (["text", "search", ""].includes(t)) return "auto";
  return null;
}
