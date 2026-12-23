/**
 * useCodes(domain) — the single source of truth for every UI dropdown.
 *
 * Reads from the CODE_VALUE master via /api/code-values/{domain}, caches one
 * fetch per domain, and returns ordered { code, label } options ready to feed a
 * <select>. Falls back to an EMPTY array when the lookup fails (e.g. backend
 * down on a dev box) — the UI degrades gracefully rather than crashing.
 *
 * The intent: replace every hardcoded TS enum array in pages/ with a single
 * line — `const grades = useCodes("GRADE_SCALE")` — so an admin can re-order /
 * rename / extend options under maker-checker, not via a code change.
 */
import { useEffect, useState } from "react";
import { codeValues, CodeValue, CodeValueSet } from "./api";

const cache = new Map<string, CodeValue[]>();
const inflight = new Map<string, Promise<CodeValue[]>>();

/**
 * The cache key: the domain alone (the unscoped values, as before), or `domain@jurisdiction` for the jurisdiction-aware
 * read (Theme T: a value scoped to jurisdictions is offered only where its jurisdiction enables it).
 */
function keyOf(domain: string, jurisdiction?: string): string {
  return jurisdiction ? `${domain}@${jurisdiction}` : domain;
}

async function fetchDomain(domain: string, jurisdiction?: string): Promise<CodeValue[]> {
  const key = keyOf(domain, jurisdiction);
  const cached = cache.get(key);
  if (cached) return cached;
  const existing = inflight.get(key);
  if (existing) return existing;
  const p = (jurisdiction ? codeValues.get(domain, jurisdiction) : codeValues.get(domain))
    .then((set) => {
      const values = set.values || [];
      cache.set(key, values);
      return values;
    })
    .catch(() => {
      cache.set(key, []);   // negative cache; an admin re-seed + invalidate refreshes
      return [];
    })
    .finally(() => inflight.delete(key));
  inflight.set(key, p);
  return p;
}

/** Load (and cache) a domain's values, optionally with the values scoped to a jurisdiction — what `useCodes` reads. */
export function loadCodes(domain: string, jurisdiction?: string): Promise<CodeValue[]> {
  return fetchDomain(domain, jurisdiction);
}

/**
 * React hook: returns the ordered values for a domain (empty until first load). With a jurisdiction, the values
 * scoped to it are offered too (cached per domain and jurisdiction).
 */
export function useCodes(domain: string, jurisdiction?: string): CodeValue[] {
  const key = keyOf(domain, jurisdiction);
  const [values, setValues] = useState<CodeValue[]>(() => cache.get(key) || []);
  useEffect(() => {
    let alive = true;
    setValues(cache.get(key) || []);
    fetchDomain(domain, jurisdiction).then((v) => { if (alive) setValues(v); });
    return () => { alive = false; };
  }, [domain, jurisdiction, key]);
  return values;
}

/** Convenience: the option-code list only (for parity with the old TS enum constants). */
export function useCodeList(domain: string): string[] {
  return useCodes(domain).map((v) => v.code);
}

/** Imperative cache reset — call after an admin approves a new CODE_VALUE revision. */
export function invalidateCodes(domain?: string) {
  if (domain) {
    for (const k of [...cache.keys()]) if (k === domain || k.startsWith(`${domain}@`)) cache.delete(k);
  } else cache.clear();
}

/** Boot-time prefetch — preload all domains so dropdowns paint on first render. */
export async function prefetchAllCodes(): Promise<void> {
  try {
    const sets: CodeValueSet[] = await codeValues.all();
    for (const s of sets) cache.set(s.domain, s.values || []);
  } catch {
    // best-effort — per-domain useCodes still fetches on demand
  }
}
