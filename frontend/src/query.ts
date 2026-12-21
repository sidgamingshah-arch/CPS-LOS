/**
 * The ONE TanStack Query client of the app (ENG-06, docs/REVIEW-RESPONSE-2026-12-13.md), mounted at the root
 * (main.tsx). `api.ts` stays the fetch layer: every query function here calls an `api.ts` function.
 *
 *  - `useAsync` (ui.tsx) is a query on this client with its old contract (same return shape, reload, deps refetch).
 *  - The reads many screens share are KEYED queries (`qk` below), so a screen reads each once and every reader sees the
 *    same answer: the gateway's auth mode, the security mode, the RBAC posture, the role → workspace map, the AI
 *    capability switches, the LLM provider, the nomenclature dictionary, each form's field policy, the PII masking
 *    policy and the case reads (the case view among them, case-header.ts `shared`).
 *  - Identity-bound keys carry the actor (`whoami`, the PII masking policy): a different person never reads the
 *    previous person's cached answer. `resetForIdentity` drops every cached answer when the identity changes.
 *  - A refused session (401 from the gateway on a normal call) is `SESSION_REFUSED_EVENT` (api.ts): the shell shows
 *    the sign-in-again dialog over the current page; signing in again calls `refetchAfterSignIn`.
 *
 * Defaults keep the pre-query behaviour: no retry (a refusal shows at once, as before), no refetch on focus or
 * reconnect (screens that re-read on focus do so explicitly).
 */
import { QueryClient, useQuery } from "@tanstack/react-query";
import { auth, governance, security } from "./api";
import { SESSION_REFUSED_EVENT } from "./session";

export { SESSION_REFUSED_EVENT };

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false, staleTime: 0 },
    mutations: { retry: false },
  },
});

/** The shared, keyed reads. */
export const qk = {
  authMode: () => ["auth-mode"] as const,
  securityMode: () => ["security-mode"] as const,
  whoami: (actor: string) => ["whoami", actor] as const,
  rbacPosture: (svc: string) => ["rbac-posture", svc] as const,
  roleWorkspace: () => ["master", "ROLE_WORKSPACE"] as const,
  aiCapabilities: () => ["ai-capabilities"] as const,
  llmConfig: () => ["llm-config"] as const,
  nomenclature: () => ["master", "NOMENCLATURE"] as const,
  fieldPolicy: (formKey: string) => ["field-policy", formKey] as const,
  piiPolicy: (actor: string) => ["pii-policy", actor] as const,
  caseRead: (key: string) => ["case-read", key] as const,
};

/** A long-lived shared read (the posture of the platform): re-read on a refetch / invalidate, never on its own. */
const SHARED = { staleTime: 5 * 60_000 } as const;

/** GET /auth/mode — the gateway's posture (the DEMO ENVIRONMENT banner). */
export function useAuthMode() {
  return useQuery({ queryKey: qk.authMode(), queryFn: () => auth.mode(), ...SHARED });
}

/** GET /config/api/security/mode — the Login screen's front door (unauthenticated). */
export function useSecurityMode() {
  return useQuery({ queryKey: qk.securityMode(), queryFn: () => security.mode(), ...SHARED });
}

/** The RBAC posture of a service (a failure reads null, as the chip expects). */
export function useRbacPosture(svc: string) {
  // ui-contract: allow optional-read — a missing posture simply hides the chip
  return useQuery({ queryKey: qk.rbacPosture(svc), queryFn: () => governance.posture(svc).catch(() => null), ...SHARED });
}

/**
 * The identity changed (a sign-in): every settled answer no screen is showing is dropped, and the queries on screen
 * re-read under the new identity. Identity-bound answers are keyed by the actor (`qk.whoami`, `qk.piiPolicy`), so the
 * new person's key is a different query and never reads the previous person's answer; a logout, and a sign-in again
 * as someone else, reload the tab, which empties the cache outright. In-flight reads are left to finish (cancelling
 * them would fail the shell's own loads at sign-in).
 */
/**
 * Which queries re-read after a sign-in: every shared, keyed read; a page's own `useAsync` read only when the gateway
 * REFUSED it (401 — it never ran, so re-running it is the read the page already asked for). A `useAsync` read that
 * answered, or failed for any other reason, re-runs only on its deps or an explicit reload, as before ENG-06: some of
 * them POST (a preview, a suggestion), and a sign-in must not repeat one without the person asking.
 */
function reReadAfterSignIn(q: { queryKey: readonly unknown[]; state: { status: string; error: unknown } }): boolean {
  if (q.queryKey[0] !== "useAsync") return true;
  const e: any = q.state.error;
  return q.state.status === "error" && e?.status === 401;
}

export function resetForIdentity(): Promise<void> {
  queryClient.removeQueries({ predicate: (q) => q.getObserversCount() === 0 && q.state.fetchStatus !== "fetching" });
  return queryClient.invalidateQueries({ predicate: reReadAfterSignIn });
}

/** After a sign-in again over the same page: the shared reads and the refused page reads re-read. */
export function refetchAfterSignIn(): Promise<void> {
  return queryClient.invalidateQueries({ predicate: reReadAfterSignIn });
}
