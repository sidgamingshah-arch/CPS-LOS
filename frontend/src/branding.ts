/**
 * Theme N — the bank's branding (the BRANDING master, Master Data → "Branding"), applied to the Studio skin: the
 * brandable :root tokens as inline custom properties on <html> (they win over :root[data-skin="studio"]), the brand
 * mark, the sign-in page and the browser title. Read from config-service's open pre-login answer
 * (`GET /config/api/security/mode` → `branding`, present only when a validated record is ACTIVE), so the sign-in page
 * is branded before anyone has a token and no path is opened for it. The last branding read is kept locally (a per-viewer
 * convenience) so a reload never flashes the shipped look; the server still decides on every read. With no active
 * record nothing is written: no inline style, the shipped names, the shipped title.
 */
import { useSyncExternalStore } from "react";
import { security } from "./api";
import { ALL_BRAND_VARS, compileBranding, type Branding } from "./branding-rules";

export type { Branding } from "./branding-rules";

const STORE_KEY = "helix.branding";
let current: Branding | null = null;
let version = 0;
const listeners = new Set<() => void>();

function readStored(): any {
  try {
    const raw = typeof localStorage === "undefined" ? null : localStorage.getItem(STORE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function applyVars(b: Branding | null) {
  try {
    const el = document.documentElement;
    for (const v of ALL_BRAND_VARS) el.style.removeProperty(v);
    if (b) for (const [k, v] of Object.entries(b.vars)) el.style.setProperty(k, v);
    if (!el.getAttribute("style")) el.removeAttribute("style");
  } catch {
    /* no document */
  }
}

/** Replace the branding (a payload or the pre-login block; null clears it) and re-render the subscribed shell. */
export function setBranding(payload: any) {
  const next = compileBranding(payload);
  if (JSON.stringify(next) === JSON.stringify(current)) return;
  current = next;
  applyVars(current);
  try {
    if (next) localStorage.setItem(STORE_KEY, JSON.stringify(payload));
    else localStorage.removeItem(STORE_KEY);
  } catch {
    /* storage unavailable: the in-memory branding still applies */
  }
  version++;
  listeners.forEach((l) => l());
}

/** Apply the locally kept branding before the first paint (main.tsx). */
export function bootBranding() {
  current = compileBranding(readStored());
  applyVars(current);
}

let lastLoad = 0;

/** (Re)read the active branding. A failed read keeps the current one. */
export async function loadBranding(force = false): Promise<void> {
  const now = Date.now();
  if (!force && now - lastLoad < 30_000) return;
  lastLoad = now;
  try {
    const m: any = await security.mode();
    setBranding(m?.branding ?? null);
  } catch {
    /* keep what is shown */
  }
}

export function branding(): Branding | null {
  return current;
}

/** The product name for titles: the bank's when branded, else "Helix". */
export function productName(): string {
  return current?.productName ?? "Helix";
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function useBranding(): Branding | null {
  useSyncExternalStore(subscribe, () => version, () => version);
  return current;
}
