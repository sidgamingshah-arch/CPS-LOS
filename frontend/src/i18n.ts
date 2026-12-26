/**
 * Theme O — the UI language (state; the rules are `i18n-rules.ts`). Follows `nomenclature.ts`: the governed masters
 * (`LANGUAGE`, `UI_TRANSLATION`) are read at sign-in and on focus, the last read is kept in localStorage for the
 * FIRST PAINT only, and a failed read keeps what is shown. The lookup is installed into `term()` (nomenclature.ts
 * `setTranslator`), so a language change re-renders every `useNomenclature()` subscriber through the same listeners.
 *
 * The person's own language is their config-service preference (`GET/PUT /config/api/preferences/me`), applied at
 * sign-in; a per-actor localStorage copy is kept for the first paint only. Before sign-in the page uses this
 * browser's last language, else the default.
 *
 * In the shipped language (`en`, the shipped default) nothing changes: `term()` returns the renamed text, `<html>`
 * keeps exactly what index.html wrote, and no bidi attribute or `<bdi>` is rendered (`isRtl()` is false). A default
 * switched to another language is translated and laid out like any other non-shipped language.
 */
import { masters, preferences } from "./api";
import { setTranslator } from "./nomenclature";
import { queryClient } from "./query";
import {
  catalogueFor, htmlAttributes, isRtlLanguage, languagesFrom, pickLanguage, translate, type Catalogue, type Language,
} from "./i18n-rules";

export { controlDir, isShipped, SHIPPED_LANGUAGE } from "./i18n-rules";
export type { Language } from "./i18n-rules";

const STORE_KEY = "helix.i18n.catalogue";
const LANG_KEY = "helix.i18n.lang";
/** The key under LANG_KEY for "this browser's last language" (the sign-in page's choice). */
const BROWSER = "";

function lsRead<T>(k: string, fallback: T): T {
  try {
    const raw = typeof localStorage === "undefined" ? null : localStorage.getItem(k);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}
function lsWrite(k: string, v: unknown) {
  try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* storage unavailable: in memory only */ }
}

type Stored = { languages: any[]; translations: any[] };
const stored = lsRead<Stored>(STORE_KEY, { languages: [], translations: [] });
let languageRecords: any[] = Array.isArray(stored.languages) ? stored.languages : [];
let translationRecords: any[] = Array.isArray(stored.translations) ? stored.translations : [];
let languages: Language[] = languagesFrom(languageRecords);
let active: Language | null = null;
let catalogue: Catalogue | null = null;

/** The `lang` index.html wrote, restored when the default language is shown again. */
const INITIAL_LANG = typeof document === "undefined" ? "en" : (document.documentElement.getAttribute("lang") ?? "en");

function chosenFor(actor: string): string | null {
  const m = lsRead<Record<string, string>>(LANG_KEY, {});
  return m && typeof m === "object" ? (m[actor] ?? null) : null;
}
function remember(actor: string, code: string) {
  const m = lsRead<Record<string, string>>(LANG_KEY, {});
  const next = { ...(m && typeof m === "object" ? m : {}), [actor]: code, [BROWSER]: code };
  lsWrite(LANG_KEY, next);
}

function applyHtml() {
  if (typeof document === "undefined") return;
  const el = document.documentElement;
  const a = htmlAttributes(active, INITIAL_LANG);
  if (el.getAttribute("lang") !== a.lang) el.setAttribute("lang", a.lang);
  if (a.dir) { if (el.getAttribute("dir") !== a.dir) el.setAttribute("dir", a.dir); } else if (el.hasAttribute("dir")) el.removeAttribute("dir");
}

/** Make `code` (or the default) the language shown; re-renders every subscriber only when something changed. */
let shownSig = "";
/** The code last asked for (kept while the language list is still unread, so a later load can honour it). */
let wanted: string | null = null;
function show(code: string | null) {
  if (code) wanted = code;
  const next = pickLanguage(languages, [wanted]);
  const nextCat = catalogueFor(translationRecords, next);
  // ui-contract-allow no-raw-json: a change signature compared in memory, never a read view
  const sig = `${next?.code ?? ""}|${next?.direction ?? ""}|${nextCat ? JSON.stringify([...nextCat.entries]) : ""}`;
  active = next;
  catalogue = nextCat;
  applyHtml();
  if (sig === shownSig) return;
  shownSig = sig;
  setTranslator(catalogue ? (renamed, shipped) => translate(catalogue, renamed, shipped) : null);
}

// First paint: the signed-in actor's last language (this tab's session), else this browser's last one.
(() => {
  let actor = "";
  try { actor = typeof sessionStorage === "undefined" ? "" : (sessionStorage.getItem("helix.actor") ?? ""); } catch { /* none */ }
  const code = (actor && chosenFor(actor)) || chosenFor(BROWSER);
  if (code) show(code);
})();

/** True while the active language is right to left (the bidi wrappers render only then). */
export function isRtl(): boolean {
  return isRtlLanguage(active);
}

/** The language shown (null = none known yet: the shipped text). */
export function activeLanguage(): Language | null {
  return active;
}

/** The ACTIVE governed languages, the default first. */
export function availableLanguages(): Language[] {
  return languages;
}

/** True while any ACTIVE UI_TRANSLATION record of the shown language says it is illustrative. */
export function illustrativeTranslation(): boolean {
  return !!catalogue?.illustrative;
}

let lastLoad = 0;
/** Bumped by every person-level act (sign-in read, choice): a slower answer for an earlier person is dropped. */
let userSeq = 0;

/** (Re)load LANGUAGE and UI_TRANSLATION; a failure keeps what is shown. */
export async function loadI18n(force = false): Promise<void> {
  const now = Date.now();
  if (!force && now - lastLoad < 30_000) return;
  lastLoad = now;
  try {
    const [langs, tr] = await Promise.all([
      queryClient.fetchQuery({ queryKey: ["master", "LANGUAGE"], queryFn: () => masters.list("LANGUAGE"), staleTime: force ? 0 : 30_000 }),
      queryClient.fetchQuery({ queryKey: ["master", "UI_TRANSLATION"], queryFn: () => masters.list("UI_TRANSLATION"), staleTime: force ? 0 : 30_000 }),
    ]);
    languageRecords = Array.isArray(langs) ? langs.map((r: any) => ({ recordKey: r?.recordKey, payload: r?.payload ?? null })) : [];
    translationRecords = Array.isArray(tr) ? tr.map((r: any) => ({ recordKey: r?.recordKey, payload: r?.payload ?? null })) : [];
    languages = languagesFrom(languageRecords);
    lsWrite(STORE_KEY, { languages: languageRecords, translations: translationRecords });
    show(wanted);   // the language asked for, against the fresh catalogue (re-renders only on a change)
  } catch {
    // fail-open: what is shown stays
  }
}

/** At sign-in: the person's own preference (config-service); a failed read keeps this browser's copy. */
export async function applyUserLanguage(actor: string): Promise<void> {
  if (!actor) return;
  const seq = ++userSeq;
  const local = chosenFor(actor);
  if (local) show(local);
  try {
    const me = await preferences.me(actor);
    if (seq !== userSeq) return;   // another person signed in (or a choice was made) meanwhile: theirs stands
    const code = me?.language && me.language !== "NOT_STATED" ? String(me.language) : null;
    if (code) {
      if (me?.source === "USER") remember(actor, code);
      show(code);
    }
  } catch {
    // keep what is shown
  }
}

/** The person chooses a language: saved as their own preference, then shown. */
export async function chooseLanguage(code: string, actor: string): Promise<void> {
  const seq = ++userSeq;
  const saved = await preferences.setLanguage(code, actor);
  const c = String(saved?.language ?? code);
  remember(actor, c);
  if (seq === userSeq) show(c);
}
