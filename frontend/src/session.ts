/**
 * The signed-in session of THIS browser tab (SEC-05, docs/REVIEW-RESPONSE-2026-12-13.md).
 *
 * The bearer lives in memory, mirrored to `sessionStorage` so a reload of the same tab keeps it. `sessionStorage` is
 * per tab and is cleared when the tab closes; it is never `localStorage`, which every tab of the origin shares and which
 * outlives the browser. A new tab therefore signs in by itself, and gets its own token.
 *
 * What is per session (sessionStorage, cleared at this tab's logout): the token, the identity it was issued to (actor +
 * roles) and this tab's position (the open screen, deal and counterparty, the last tab used in each workbench).
 * What is NOT (localStorage, survives a logout, never cleared by one): identity-free preferences (navigation panel,
 * table views, dock state) and the per-actor maps keyed by the actor's name (navigation mode, recent deals) — another
 * actor never reads them, and one tab's logout never touches another tab's data.
 *
 * Cross-tab: nothing here listens to the `storage` event, deliberately. `sessionStorage` raises no event in another
 * tab, and a logout in one tab revokes only that tab's token (each tab signed in for itself). A tab whose token the
 * gateway refuses finds out on its next request (the sign-in-again dialog), never by another tab's broadcast.
 *
 * Dependency-free (no imports): `scripts/session-selftest.mjs` loads it directly in node.
 */

export const TOKEN_KEY = "helix.token";
export const ACTOR_KEY = "helix.actor";
export const ROLES_KEY = "helix.roles";
export const VIEW_KEY = "helix.view";
export const REF_KEY = "helix.ref";
export const CP_KEY = "helix.cp";
/** {workbenchKey: screenKey} — re-exported by workbenches.ts as LAST_TAB_KEY. */
export const LAST_TAB_KEY = "helix.wb.lastTab";
/** A one-shot, quiet line for the Login screen after a logout the server could not record. */
export const LOGOUT_NOTE_KEY = "helix.logout.note";

/** Every key this module clears at logout: all of them per-tab (sessionStorage). */
export const SESSION_KEYS: readonly string[] = [TOKEN_KEY, ACTOR_KEY, ROLES_KEY, VIEW_KEY, REF_KEY, CP_KEY, LAST_TAB_KEY];

/**
 * Keys an older build kept in localStorage that are per-session now. A value found there is REMOVED, never adopted:
 * a token another build left behind in the shared store is exactly what SEC-05 takes away. `helix.recentDeals` was an
 * un-keyed array (whose deals, nobody knows), replaced by the per-actor map RECENT_DEALS_KEY.
 */
export const LEGACY_LOCAL_KEYS: readonly string[] = [...SESSION_KEYS, "helix.recentDeals"];

/** localStorage {actor: [deal refs]} — per actor, so it survives a logout and never shows to someone else. */
export const RECENT_DEALS_KEY = "helix.recentDeals.byActor";

/* ---------------------------------------------------------------- best-effort storage (never throws) */

type Store = { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void };
const ss = (): Store | null => { try { return (globalThis as any).sessionStorage ?? null; } catch { return null; } };
const ls = (): Store | null => { try { return (globalThis as any).localStorage ?? null; } catch { return null; } };

export function sessionGet(k: string, fallback = ""): string {
  try { return ss()?.getItem(k) ?? fallback; } catch { return fallback; }
}
export function sessionSet(k: string, v: string): void { try { ss()?.setItem(k, v); } catch { /* best-effort */ } }
export function sessionDel(k: string): void { try { ss()?.removeItem(k); } catch { /* best-effort */ } }

/* ---------------------------------------------------------------- the token */

let memToken: string | null = null;
let migrated = false;

/** Remove what an older build left in localStorage (idempotent; runs on the first read of the session). */
export function migrateLegacyStorage(): string[] {
  migrated = true;
  const removed: string[] = [];
  const store = ls();
  if (!store) return removed;
  for (const k of LEGACY_LOCAL_KEYS) {
    try {
      if (store.getItem(k) !== null) { store.removeItem(k); removed.push(k); }
    } catch { /* best-effort */ }
  }
  return removed;
}

/** The bearer of this tab: memory first, else this tab's sessionStorage (a reload). Never localStorage. */
export function sessionToken(): string | null {
  if (!migrated) migrateLegacyStorage();
  if (memToken) return memToken;
  const t = sessionGet(TOKEN_KEY, "");
  memToken = t || null;
  return memToken;
}

/** Hold a token (memory + this tab's sessionStorage), or forget it (null). */
export function setSessionToken(token: string | null): void {
  if (!migrated) migrateLegacyStorage();
  memToken = token || null;
  if (memToken) sessionSet(TOKEN_KEY, memToken); else sessionDel(TOKEN_KEY);
}

/** The identity this tab's token was issued to. */
export function sessionIdentity(): { actor: string; roles: string[] } {
  let roles: string[] = [];
  try { const v = JSON.parse(sessionGet(ROLES_KEY, "[]")); if (Array.isArray(v)) roles = v.map(String); } catch { /* none */ }
  return { actor: sessionGet(ACTOR_KEY, ""), roles };
}

export function setSessionIdentity(actor: string, roles: string[]): void {
  if (actor) sessionSet(ACTOR_KEY, actor); else sessionDel(ACTOR_KEY);
  // ui-contract-allow no-raw-json: browser storage (this tab's sessionStorage), never a read view
  sessionSet(ROLES_KEY, JSON.stringify(roles ?? []));
}

/** Forget this tab's session: memory and this tab's sessionStorage only. localStorage is not touched. */
export function clearSession(): void {
  memToken = null;
  for (const k of SESSION_KEYS) sessionDel(k);
}

/* ---------------------------------------------------------------- a refused session */

/**
 * Fired (a window CustomEvent) by api.ts when the gateway refuses this tab's bearer with a 401 on a normal call. The
 * shell answers with the sign-in-again dialog over the current page — never a reload, so the page and its unsent
 * input stay (ENG-06). Detail: {path}.
 */
export const SESSION_REFUSED_EVENT = "helix:session-refused";

/* ---------------------------------------------------------------- logout */

export type LogoutOutcome = {
  /** The gateway's answer: 204 recorded; 401 the token was already refused; 409 oidc / ldap; 502 not recorded; 0 unreachable. */
  status: number;
  /** A quiet sentence for the Login screen when the server did not confirm the logout, else null. */
  note: string | null;
};

/**
 * Sign this tab out: `POST /auth/logout` with this tab's bearer (best effort — whatever it answers, the tab forgets the
 * token), then clear this tab's session. Another tab's session and every localStorage value are left as they are.
 */
/** How long Logout waits for the gateway to record the sign-out before clearing the tab anyway. */
export const LOGOUT_TIMEOUT_MS = 5000;

export async function logout(gateway: string, fetchImpl: typeof fetch = fetch): Promise<LogoutOutcome> {
  const token = sessionToken();
  let status = 0;
  if (token) {
    try {
      // Bounded: a gateway that never answers must not leave the tab signed in (the tab is cleared regardless).
      const ctl = typeof AbortController === "function" ? new AbortController() : null;
      const timer = ctl ? setTimeout(() => ctl.abort(), LOGOUT_TIMEOUT_MS) : null;
      try {
        const res = await fetchImpl(`${gateway}/auth/logout`, {
          method: "POST", headers: { Authorization: `Bearer ${token}` }, credentials: "omit",
          signal: ctl?.signal,
        });
        status = res.status;
      } finally { if (timer) clearTimeout(timer); }
    } catch { status = 0; }
  }
  clearSession();
  const note = !token || status === 204 || status === 200 || status === 401 || status === 409 ? null
    : status === 0
      ? "Signed out on this tab. The server could not be reached to record the sign-out; the session ends when its token expires."
      : `Signed out on this tab. The server could not record the sign-out (HTTP ${status}); the session ends when its token expires.`;
  if (note) sessionSet(LOGOUT_NOTE_KEY, note); else sessionDel(LOGOUT_NOTE_KEY);
  return { status, note };
}

/** The logout note, read once (the Login screen shows it, then it is gone). */
export function takeLogoutNote(): string | null {
  const n = sessionGet(LOGOUT_NOTE_KEY, "");
  sessionDel(LOGOUT_NOTE_KEY);
  return n || null;
}

/* ---------------------------------------------------------------- recent deals, per actor (localStorage) */

export function recentDealsOf(actor: string, max = 8): string[] {
  if (!actor) return [];
  try {
    const v = JSON.parse(ls()?.getItem(RECENT_DEALS_KEY) ?? "{}");
    const list = v && typeof v === "object" && !Array.isArray(v) ? v[actor] : null;
    return Array.isArray(list) ? list.filter((r: unknown) => typeof r === "string").slice(0, max) : [];
  } catch { return []; }
}

export function writeRecentDeals(actor: string, refs: string[]): void {
  if (!actor) return;
  try {
    const store = ls();
    if (!store) return;
    let v: any = {};
    try { v = JSON.parse(store.getItem(RECENT_DEALS_KEY) ?? "{}"); } catch { v = {}; }
    if (!v || typeof v !== "object" || Array.isArray(v)) v = {};
    store.setItem(RECENT_DEALS_KEY, JSON.stringify({ ...v, [actor]: refs }));
  } catch { /* best-effort */ }
}
