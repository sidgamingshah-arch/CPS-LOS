/**
 * Nomenclature — the bank's own names for the platform's terms, kept in ONE place (the NOMENCLATURE master,
 * Master Data → "Nomenclature"). A record's payload is {term, label, termPlural?, labelPlural?, active?}:
 * `term` is the shipped name ("Facility amount", "Counterparty"), `label` the bank's ("Limit amount",
 * "Customer"). Rename a term once and every screen follows: the shared label points apply it — form fields
 * (label + hint), table headers (and CSV), figure tiles, key / value labels, page titles, tabs, the context
 * bars and the navigation — so no screen keeps the old name.
 *
 * The rule is the server's (helix-common `Nomenclature`): a term matches as a whole phrase, case-insensitively,
 * never inside a longer word; longer terms win over overlapping shorter ones; each occurrence is renamed once;
 * the replacement takes the occurrence's case (ALL CAPS, Capitalised, lower case — an acronym label keeps its
 * capitals). `active: false` retires a rename. With no dictionary (none authored, or config unreachable) every
 * text passes through unchanged.
 */
import { useSyncExternalStore } from "react";
import { masters } from "./api";
import { qk, queryClient } from "./query";

import { applyNomenclature, compileNomenclature, type Rules } from "./nomenclature-rules";

export { applyNomenclature, compileNomenclature } from "./nomenclature-rules";

// The last dictionary this browser read is kept locally (a per-viewer convenience) and applied from the first
// paint, so a reload never flashes the shipped names before the master answers; the master still decides — it is
// re-read at sign-in and on focus, and a cleared or blocked storage simply starts from no dictionary.
const STORE_KEY = "helix.nomenclature";

function readStored(): any[] {
  try {
    const raw = typeof localStorage === "undefined" ? null : localStorage.getItem(STORE_KEY);
    const v = raw ? JSON.parse(raw) : null;
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

let rules: Rules | null = compileNomenclature(readStored());
let version = 0;
const listeners = new Set<() => void>();

/**
 * Theme O: the UI language's exact whole-text lookup (i18n.ts registers it). It receives the renamed text and the
 * shipped one and returns the translation, else the renamed text — so with no translator, or in the default
 * language, `term` is byte-identical to the rename alone.
 */
type Translator = (renamed: string, shipped: string) => string;
let translator: Translator | null = null;

/** A text with every active term renamed (the current dictionary), then in the UI language when one is chosen. */
export function term(text: string): string {
  const renamed = applyNomenclature(rules, text);
  return translator ? translator(renamed, text) : renamed;
}

/** Theme O: install (or remove) the UI-language lookup and re-render every subscribed screen through the same listeners. */
export function setTranslator(t: Translator | null) {
  translator = t;
  version++;
  listeners.forEach((l) => l());
}

/** `term` for a label that may not be a string (a node is returned unchanged). */
export function termNode<T>(node: T): T | string {
  return typeof node === "string" ? term(node) : node;
}

/** Replace the dictionary and re-render every subscribed screen. */
export function setNomenclature(records: any[]) {
  rules = compileNomenclature(records);
  try {
    // only what the rule needs: each record's payload (term, label, plurals, active)
    localStorage.setItem(STORE_KEY, JSON.stringify((records || []).map((r) => ({ payload: r?.payload ?? null }))));
  } catch {
    // storage unavailable: the in-memory dictionary still applies
  }
  version++;
  listeners.forEach((l) => l());
}

let lastLoad = 0;

/**
 * (Re)load the dictionary from the NOMENCLATURE master — a keyed query on the app's query client (query.ts), so
 * concurrent loads share one request. A failure keeps the current one.
 */
export async function loadNomenclature(force = false): Promise<void> {
  const now = Date.now();
  if (!force && now - lastLoad < 30_000) return;
  lastLoad = now;
  try {
    const recs = await queryClient.fetchQuery({ queryKey: qk.nomenclature(), queryFn: () => masters.list("NOMENCLATURE"), staleTime: force ? 0 : 30_000 });
    setNomenclature(Array.isArray(recs) ? recs : []);
  } catch {
    // fail-open: names stay as they are
  }
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

/** Subscribe a component to dictionary changes (returns the version, so it re-renders on a reload). */
export function useNomenclature(): number {
  return useSyncExternalStore(subscribe, () => version, () => version);
}
