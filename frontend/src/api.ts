// Thin client over the Helix API gateway. A login mints a bearer token; the gateway
// verifies it and injects the verified X-Actor (PRD §9/§11 human accountability), so
// the actor can no longer be spoofed. We still send X-Actor as a hint, but a present
// token always wins server-side.

const GATEWAY: string =
  (import.meta as any).env?.VITE_GATEWAY_URL || "http://localhost:8080";

export type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

import {
  SESSION_REFUSED_EVENT, STEP_UP_PATH, isStepUpRequired, logout as sessionLogout, sessionToken, setSessionToken,
  stepUp as sessionStepUp, type StepUpOutcome,
} from "./session";

// The bearer is THIS tab's (session.ts, SEC-05): memory + sessionStorage, never the shared, long-lived store.
export function setAuthToken(token: string | null) { setSessionToken(token); }
const currentToken = () => sessionToken();

// Auth endpoints that must NOT trigger the generic 401 → sign-in-again interceptor:
//  - the login POST mints a token, so a 401 there is a bad-credentials message, not an
//    expired session;
//  - /auth/me + /security/whoami are the boot token-validation probes — their 401 is
//    handled explicitly by App's boot check (clear session + render Login, no reload),
//    which keeps the flow single-owner and loop-free;
//  - the step-up POST (Theme R) answers a wrong password with 401 too: the step-up dialog shows it, the session stays.
const AUTH_EXEMPT_PATHS = [
  "/config/api/auth/login",
  "/config/api/auth/me",
  "/config/api/security/whoami",
  STEP_UP_PATH,
  // U4 lane d: the first-sign-in password change answers a wrong current password with 401; its dialog shows it.
  "/config/api/auth/password",
];
const isAuthExempt = (path: string) => AUTH_EXEMPT_PATHS.some((p) => path.startsWith(p));

// A restored/expired token that the gateway rejects (401) on a normal API call: forget the refused token and tell
// the shell (SESSION_REFUSED_EVENT), which shows the sign-in-again dialog OVER the current page — never a reload, so
// the page and its unsent form input survive (ENG-06). Guarded on a token having been sent, so the login request
// itself (no token yet) can never trigger it.
function handleUnauthorized(path: string, sentToken: string | null) {
  // A late 401 for a token that is no longer this tab's (the person has since signed in again) says nothing about the
  // current session: it must neither forget the new token nor reopen the dialog.
  if (!sentToken || currentToken() !== sentToken) return;
  setSessionToken(null);
  try { window.dispatchEvent(new CustomEvent(SESSION_REFUSED_EVENT, { detail: { path } })); } catch { /* non-browser env */ }
}

// Raise a request failure that also carries the HTTP status, so callers (e.g. App's boot
// token check) can branch on 401 without string-matching. Message stays first-class, so
// existing `catch (e) { e.message }` callers are unaffected.
function fail(status: number, message: string): never {
  const err = new Error(message) as Error & { status?: number };
  err.status = status;
  throw err;
}

/* ---- human error messages (contract §8A: no JSON body and no HTML ever reaches an Error message) ----
   A failed response's body is usually the services' ApiError JSON ({timestamp, status, error, message,
   details}); its `message` is the human sentence the refusal classifier reads. But a body can also be a
   Tomcat / Netty / proxy HTML page (an illegal character in the request target → HTML 400, a gateway
   timeout → HTML 502 / 504), or plain text. None of that may surface as "Unexpected token '<'…" or as a
   pasted JSON / HTML body: the message names the HTTP status instead. */
const MARKUP_RE = /<!doctype|<html[\s>]|<head[\s>]|<body[\s>]|<\/?(div|p|h1|h2|pre|title|center|hr)[\s>]/i;
const PLAIN_TEXT_MAX = 300;

/** The body parsed as JSON, or `undefined` when it is not JSON (empty → null). */
function parseJsonBody(text: string): { json: true; data: any } | { json: false } {
  if (!text) return { json: true, data: null };
  try { return { json: true, data: JSON.parse(text) }; } catch { return { json: false }; }
}

/** "The server returned an unexpected response (HTTP 502 Bad Gateway)". */
function unexpectedResponse(status: number, statusText?: string): string {
  return `The server returned an unexpected response (HTTP ${status}${statusText ? ` ${statusText}` : ""})`;
}

/**
 * A message that quotes an upstream's raw body ('origination-service unavailable: 409 Conflict:
 * "{"timestamp":…,"message":"Deal is locked"}"') keeps its own words and the upstream's message only:
 * '… 409 Conflict: Deal is locked'. An embedded HTML page is cut at its first tag.
 */
function stripEmbeddedBody(message: string): string {
  let m = message;
  const j = m.search(/[{[]\s*"[^"\n]{1,60}"\s*:/);
  if (j >= 0) {
    const inner = /"(?:message|detail|error_description)"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(m.slice(j));
    let quoted = "";
    if (inner) { try { quoted = JSON.parse(`"${inner[1]}"`); } catch { quoted = inner[1]; } }
    m = `${m.slice(0, j).replace(/[\s:"'(]+$/, "")}${quoted ? `: ${stripEmbeddedBody(quoted)}` : ""}`;
  }
  const h = m.search(MARKUP_RE);
  if (h >= 0) m = m.slice(0, h).replace(/[\s:"'(]+$/, "");
  return m.trim();
}

/** The human sentence a parsed error body states: ApiError.message, else detail / title / error. */
function messageOfBody(data: any): string | undefined {
  if (typeof data === "string") return data.trim() || undefined;
  if (!data || typeof data !== "object") return undefined;
  for (const k of ["message", "detail", "error_description", "title", "error"]) {
    const v = data[k];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return undefined;
}

/**
 * The human message for a failed response: the ApiError's own `message` (what the refusal classifier
 * reads — unchanged), any raw upstream body it quotes reduced to that body's message; a short plain-text
 * body as is; an HTML page or any other non-JSON body → "The server returned an unexpected response
 * (HTTP n …)". An empty body or a JSON body with no message → the status text, else "Request failed
 * (HTTP n)". Never a JSON body, never HTML.
 */
export function errorMessageFrom(status: number, statusText: string | undefined, text: string | null | undefined): string {
  const t = String(text ?? "").trim();
  const st = String(statusText ?? "").trim();
  const parsed = parseJsonBody(t);
  if (parsed.json) {
    const m = messageOfBody(parsed.data);
    const clean = m ? stripEmbeddedBody(m) : "";
    if (clean) return clean;
  } else if (!MARKUP_RE.test(t) && t.length <= PLAIN_TEXT_MAX && !/^[<{[]/.test(t)) {
    const clean = stripEmbeddedBody(t);
    if (clean) return clean;
  } else {
    return unexpectedResponse(status, st);
  }
  return st || `Request failed (HTTP ${status})`;
}

/** Read a response: a failure throws the human message with its status; a 2xx that is not JSON throws
 *  a friendly message rather than a SyntaxError ("Unexpected token '<'…"). */
async function readJson<T>(res: Response, onFail?: () => void): Promise<T> {
  const text = await res.text();
  if (!res.ok) {
    onFail?.();
    fail(res.status, errorMessageFrom(res.status, res.statusText, text));
  }
  const parsed = parseJsonBody(text);
  if (!parsed.json) throw new Error(unexpectedResponse(res.status, res.statusText));
  return parsed.data as T;
}

/* ---- step-up (Theme R) ----
   When the governed LOGIN_POLICY lists an act for a recent re-authentication, the service refuses it 403
   `STEP_UP_REQUIRED: …`. The shell's step-up dialog (StepUpDialog.tsx, registered here while it is mounted) asks for
   the password again; on success session.ts has swapped this tab's token for the re-authenticated one and the refused
   request is sent again ONCE with it. Cancelled, failed or with no dialog mounted, the original refusal is the
   caller's, unchanged (useAction shows it as before). Only call() / postForm() take part — never the anonymous portal
   calls, never the auth endpoints themselves. Concurrent refusals share one dialog. */
export type StepUpHandler = (refusal: string) => Promise<boolean>;
let stepUpHandler: StepUpHandler | null = null;
let stepUpPending: Promise<boolean> | null = null;
/** The last completed step-up: a request refused under `from` while it ran is retried with `to` without asking again. */
let lastStepUp: { from: string; to: string } | null = null;

/** The step-up dialog registers itself (mounted once by the shell); the returned function unregisters it. */
export function registerStepUpHandler(h: StepUpHandler): () => void {
  stepUpHandler = h;
  return () => { if (stepUpHandler === h) stepUpHandler = null; };
}

/** True when `e` is a step-up refusal of `path` and this tab now holds a re-authenticated token to retry with. */
async function steppedUp(path: string, e: any, sentToken: string | null): Promise<boolean> {
  if (e?.status !== 403 || !isStepUpRequired(e?.message) || isAuthExempt(path) || !sentToken) return false;
  if (lastStepUp && lastStepUp.from === sentToken && currentToken() === lastStepUp.to) return true;
  if (!stepUpPending) {
    const h = stepUpHandler;
    if (!h) return false;
    // A dialog that fails is a step-up not given: the caller keeps its refusal.
    const p = (async () => { try { return await h(String(e.message)); } catch { return false; } })();
    stepUpPending = p;
    void p.then(() => { if (stepUpPending === p) stepUpPending = null; });
  }
  const ok = await stepUpPending;
  const now = currentToken();
  if (!ok || !now || now === sentToken) return false;
  lastStepUp = { from: sentToken, to: now };
  return true;
}

async function callOnce<T>(path: string, method: Method, body: unknown, actor: string, authToken: string | null): Promise<T> {
  const hadToken = !!authToken;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  // No identity → send NO X-Actor (never fabricate a default principal); a real login sets it.
  if (actor) headers["X-Actor"] = actor;
  if (authToken) headers["Authorization"] = "Bearer " + authToken;
  const res = await fetch(GATEWAY + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return readJson<T>(res, () => { if (res.status === 401 && hadToken && !isAuthExempt(path)) handleUnauthorized(path, authToken); });
}

async function call<T>(path: string, method: Method, body?: unknown, actor = ""): Promise<T> {
  const sent = currentToken();
  try {
    return await callOnce<T>(path, method, body, actor, sent);
  } catch (e) {
    if (!(await steppedUp(path, e, sent))) throw e;
    // ONCE, with the re-authenticated token: a second refusal is the caller's to show.
    return callOnce<T>(path, method, body, actor, currentToken());
  }
}

// Multipart POST for real file uploads. Deliberately does NOT set Content-Type — the browser sets
// the multipart boundary itself. Forwards X-Actor + the bearer token exactly like call().
async function postFormOnce<T>(path: string, form: FormData, actor: string, authToken: string | null): Promise<T> {
  const hadToken = !!authToken;
  const headers: Record<string, string> = {};
  if (actor) headers["X-Actor"] = actor;
  if (authToken) headers["Authorization"] = "Bearer " + authToken;
  const res = await fetch(GATEWAY + path, { method: "POST", headers, body: form });
  return readJson<T>(res, () => { if (res.status === 401 && hadToken && !isAuthExempt(path)) handleUnauthorized(path, authToken); });
}
async function postForm<T>(path: string, form: FormData, actor = ""): Promise<T> {
  const sent = currentToken();
  try {
    return await postFormOnce<T>(path, form, actor, sent);
  } catch (e) {
    if (!(await steppedUp(path, e, sent))) throw e;
    return postFormOnce<T>(path, form, actor, currentToken());
  }
}

// ANONYMOUS calls for the external counterparty portal (critic correction 3). The one-time token
// in the PATH is the only credential: an internal user's Bearer token (this tab's session, possibly
// a shared browser) and X-Actor must never ride along on a portal request, so these two never
// read `authToken` or take an actor. A 401 here is a bad/expired token, never a session to tear down.
async function callAnon<T>(path: string, method: Method, body?: unknown, extra?: Record<string, string>): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json", ...(extra ?? {}) };
  const res = await fetch(GATEWAY + path, {
    method, headers, credentials: "omit",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return readJson<T>(res);
}
async function postFormAnon<T>(path: string, form: FormData, extra?: Record<string, string>): Promise<T> {
  const res = await fetch(GATEWAY + path, { method: "POST", body: form, credentials: "omit", headers: extra });
  return readJson<T>(res);
}

// ---- authentication ----
export type LoginResult = {
  token: string; actor: string; displayName: string;
  expiresInSeconds: number; roles: string[];
  /** U4 lane d: present (true) only on a first sign-in with an initial credential; a new password is set first. */
  passwordChangeRequired?: boolean;
};
export const auth = {
  /**
   * U4 lane d: replace an initial credential. Sent with the INITIAL token it is given as the bearer, through fetch on
   * the gateway (as session.ts's step-up is), never through call(): before onLogin this tab holds no session. The
   * token and the passwords live only in the caller's state; nothing here stores or logs them. A refusal is the
   * server's own sentence.
   */
  changePassword: async (initialToken: string, currentPassword: string, newPassword: string): Promise<LoginResult> => {
    let res: Response;
    try {
      res = await fetch(`${GATEWAY}/config/api/auth/password`, {
        method: "POST", credentials: "omit", cache: "no-store",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${initialToken}` },
        // ui-contract-allow no-raw-json: the request body, never a read view
        body: JSON.stringify({ currentPassword, newPassword }),
      });
    } catch {
      throw new Error("The server could not be reached to set your password. Try again.");
    }
    let text = "";
    try { text = await res.text(); } catch { text = ""; }
    let body: any = null;
    try { body = text ? JSON.parse(text) : null; } catch { body = null; }
    if (!res.ok) {
      const m = typeof body?.message === "string" && body.message.trim() ? body.message.trim()
        : `The password could not be set (HTTP ${res.status}).`;
      throw new Error(m);
    }
    return body as LoginResult;
  },
  login: (username: string, password: string) =>
    call<LoginResult>("/config/api/auth/login", "POST", { username, password }),
  me: () => call<{ actor: string; roles: string[]; expiresAtMillis: number }>(
    "/config/api/auth/me", "GET"),
  mode: () => call<{ mode: string; enforced: boolean; securityMode?: string }>("/auth/mode", "GET"),
  /** Sign THIS tab out at the gateway (POST /auth/logout with the bearer) and forget its session, whatever the answer. */
  logout: () => sessionLogout(GATEWAY),
  /**
   * Theme R step-up: the password again for this tab's session (POST /config/api/auth/step-up with the bearer). On
   * success this tab holds the re-authenticated token (session.ts); a refusal is the server's own sentence.
   */
  stepUp: (password: string): Promise<StepUpOutcome> =>
    sessionStepUp(GATEWAY, password, fetch, (status, statusText, text) => errorMessageFrom(status, statusText, text)),
};

// ---- SSO / real authentication (helix.security.mode: none | oidc | ldap) ----
// `mode` is UNAUTHENTICATED so the SPA can read it before login to decide between the
// mock/actor-selector login (none) and the Authorization-Code + PKCE SSO redirect (oidc).
export type OidcClientConfig = {
  authorizationUri?: string; tokenUri?: string; clientId?: string;
  scopes?: string; redirectUri?: string;
};
export type SecurityMode = {
  mode: string; oidc: boolean; ldap: boolean; secured: boolean;
  oidcClient?: OidcClientConfig;
  /** Theme N: the ACTIVE, validated BRANDING record's presentation fields; absent when none is active. */
  branding?: any;
};
export const security = {
  mode: () => call<SecurityMode>("/config/api/security/mode", "GET"),
  whoami: () => call<{ actor: string; roles: string[]; authenticated: boolean; mode: string }>(
    "/config/api/security/whoami", "GET"),
};

// ---- config / abstraction layer ----
export const config = {
  jurisdictions: () => call<any[]>("/config/api/jurisdictions", "GET"),
  pack: (jurisdiction: string, type: string) =>
    call<any>(`/config/api/rulepacks?jurisdiction=${jurisdiction}&type=${type}`, "GET"),
  // ---- G6 rule-pack authoring (draft -> dual sign-off -> activate) ----
  drafts: () => call<any[]>("/config/api/rulepacks/drafts", "GET"),
  createRulePack: (
    body: { code: string; type: string; jurisdiction: string; effectiveFrom: string; payload: any },
    actor: string,
  ) => call<any>("/config/api/rulepacks", "POST", body, actor),
  signoff: (id: number, control: "policy" | "model-risk", actor: string) =>
    call<any>(`/config/api/rulepacks/${id}/signoff?control=${control}`, "POST", undefined, actor),
  // Resolve the active FINANCIAL_TEMPLATE (chart-of-accounts augmentation + extraction map) for a
  // deal's (jurisdiction, sector, segment). Returns the governed MasterRecord (payload carries
  // templateKey / extraInputLines / extraDerivedLines / extraRatios / extractionMap).
  resolveFinancialTemplate: (jurisdiction?: string, sector?: string, segment?: string) => {
    const q = new URLSearchParams();
    if (jurisdiction) q.set("jurisdiction", jurisdiction);
    if (sector) q.set("sector", sector);
    if (segment) q.set("segment", segment);
    return call<any>(`/config/api/financial-templates/resolve?${q.toString()}`, "GET");
  },
};

// ---- AI governance (capability on/off switch with per-jurisdiction override) ----
export type AiGovernanceMap = {
  jurisdiction: string | null;
  capabilities: Record<string, { enabled: boolean; description: string; source: string }>;
};
export const governance = {
  capabilities: () => call<{ key: string; description: string }[]>(
    "/config/api/governance/ai/capabilities", "GET"),
  resolved: (jurisdiction?: string) => call<AiGovernanceMap>(
    "/config/api/governance/ai/resolved" + (jurisdiction ? `?jurisdiction=${jurisdiction}` : ""),
    "GET"),
  setEnabled: (key: string, enabled: boolean, jurisdiction: string | null, actor: string) =>
    call<any>("/config/api/masters/AI_GOVERNANCE", "POST",
      { recordKey: key, jurisdiction, payload: { enabled } }, actor),
  approve: (recordId: number, actor: string) =>
    call<any>(`/config/api/masters/records/${recordId}/approve`, "POST", undefined, actor),
  // Drop the AiGovernanceClient snapshot on every AI service so an approved toggle
  // takes effect immediately (instead of waiting out the cache TTL).
  invalidateCaches: () =>
    Promise.allSettled(
      ["counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limits"]
        .map((s) => call<any>(`/${s}/api/governance/ai/cache/invalidate`, "POST"))),
  // G7 — effective RBAC governance posture on a service (query a downstream service, not
  // config-service, which has no ActorDirectory bean).
  posture: (svc = "decision") =>
    call<{ service: string; failClosed: boolean; source: string; simulateOutage: boolean }>(
      `/${svc}/api/governance/rbac/posture`, "GET"),
};

// ---- governed LLM chokepoint: masked config + token-usage telemetry ----
// A single governed LLM chokepoint fronts every AI capability. config-service owns the masked
// provider config (the API key is WRITE-ONLY — set on save, NEVER returned). A save fans a
// cache-invalidate across every service so the new config takes effect at once. Usage telemetry
// (tokens per capability per call) is captured at that chokepoint and read back per service.

// Services hosting the LLM cache-invalidate endpoint (config-service caches its own effective
// config too, so it is included). Gateway strips the first segment (see application.yml routes).
const LLM_SERVICES = [
  "config", "counterparty", "origination", "risk", "decision",
  "portfolio", "copilot", "limits", "workflow",
];
// The subset that actually issues LLM calls — their usage summaries are merged for the dashboard.
const LLM_USAGE_SERVICES = ["decision", "risk", "origination", "counterparty", "copilot", "portfolio"];

export type LlmConfig = {
  provider: string;
  baseUrl: string;
  model: string;
  /** Theme C4: the operator's label for the model — LLM_PRICE prices calls by provider + this label. */
  modelLabel?: string;
  timeoutMs: number;
  maxTokens: number;
  temperature: number;
  anthropicVersion: string;
  azureApiVersion: string;
  capabilityModels: Record<string, string>;
  apiKeySet: boolean;
};
/**
 * The Theme C safety outcomes the ledger counts APART from answers (helix-common LlmUsageController): a model
 * abstention is a safe outcome, never a figure; a withheld answer, an egress refusal and a call whose case data
 * carried instruction-like text are counted too. Optional: a service on an older build does not report them.
 */
export type LlmSafetyCounts = {
  abstainedCalls?: number;
  quarantinedCalls?: number;
  egressRefusedCalls?: number;
  injectionFlaggedCalls?: number;
};
export type LlmUsageCapability = LlmSafetyCounts & {
  capability: string;
  calls: number;
  promptTokens: number;
  completionTokens: number;
  totalTokens: number;
  configuredCalls: number;
};
export type LlmUsageSummary = LlmSafetyCounts & {
  calls: number;
  promptTokens: number;
  completionTokens: number;
  totalTokens: number;
  configuredCalls: number;
  byCapability: LlmUsageCapability[];
};
export type LlmUsageRow = {
  service: string;
  capability: string;
  subjectRef: string;
  provider: string;
  model: string;
  promptTokens: number;
  completionTokens: number;
  totalTokens: number;
  configured: boolean;
  success: boolean;
  latencyMs: number;
  error: string | null;
  occurredAt: string;
  /** ANSWERED | ABSTAINED | QUARANTINED | EGRESS_REFUSED | FAILED | NOT_CONFIGURED; null on an older row (Theme C). */
  outcome?: string | null;
  /** The boundary's safety flags for the call (injection signals, abstention, egress), comma-joined; null when none. */
  safetyFlags?: string | null;
  /** Theme C4: whether a model was called (false: provider none, egress refused, a no-call abstention); null on older rows. */
  modelCall?: boolean | null;
  /** Theme C4: the operator's label for the model (the price key with the provider); null when none was declared. */
  modelLabel?: string | null;
  /** Theme C4: the kind of an ABSTAINED outcome. */
  abstentionKind?: string | null;
  /** Theme C4: the confidence the capability reported for this call's output; null when it states none. */
  confidence?: number | null;
  id?: number;
};

// ---- Theme C4: AI telemetry (decision-service /api/ai/telemetry — every service's ledger, one period) ----
/** Cost of a set of calls in ONE currency with a basis; amount is null unless basis is SINGLE_CURRENCY. */
export type AiCost = {
  basis: "SINGLE_CURRENCY" | "NOT_STATED" | "NO_MODEL_CALL" | "FX_UNAVAILABLE";
  amount: number | null;
  currency: string | null;
  byCurrency: Record<string, number>;
  pricedModelCalls: number;
  unpricedModelCalls: number;
  unpriced: { provider: string | null; modelLabel: string | null; modelCalls: number; reason: string }[];
  note: string | null;
};
export type AiGateTally = { decided: number; confirmed: number; rejected: number; editedBeforeConfirm: number | null };
export type AiHumanGate = {
  capability: string;
  gate: string;
  editGate: boolean;
  modelDrafted: AiGateTally;
  deterministic: AiGateTally;
  provenanceNotStated: number;
  editRate: number | null;
  editRateBasis: string;
  rejectionRate: number | null;
  rejectionRateBasis: string;
};
export type AiConfidence = {
  n: number; min?: number; median?: number; max?: number; note?: string;
  buckets?: { from: number; to: number; count: number }[];
};
export type AiTelemetryRow = {
  capability: string;
  service: string;
  serviceKey: string;
  gatewayPrefix: string;
  calls: number;
  modelCalls: number;
  outcomes: Record<string, number>;
  noCallAbstentions: number;
  abstentionsByKind: Record<string, number>;
  injectionFlagged: number;
  modelAnswers: number;
  withheldRate: number | null;
  latency: { basis: string; n: number; p50Ms: number | null; p95Ms: number | null };
  tokens: { prompt: number; completion: number; total: number };
  unlabelledModelCalls: number;
  confidence: AiConfidence;
  trend: Record<"calls" | "modelCalls" | "failed" | "withheld" | "abstained" | "tokens" | "p50Ms", (number | null)[]>;
  humanGate: AiHumanGate | null;
  cost: AiCost;
};
export type AiTelemetry = {
  from: string; to: string; bucket: string; buckets: string[]; generatedAt: string;
  sources: { service: string; status: "OK" | "NOT_STATED"; reason: string | null; humanGates: string; humanGatesReason: string | null }[];
  prices: { master: string; status: string; reason: string | null; records: number };
  totals: {
    calls: number; modelCalls: number; noCallAbstentions: number; outcomes: Record<string, number>;
    injectionFlagged: number; tokens: { prompt: number; completion: number; total: number }; cost: AiCost;
  };
  hallucinationProxy: {
    withheld: number; modelAnswers: number; withheldRate: number | null; basis: string;
    aicam: {
      status: "OK" | "NOT_STATED"; reason: string | null; windowDays: number; windowNote: string; source: string;
      runs?: number; blocksDrafted?: number; blocksFailed?: number; untraceableFigures?: number;
      untraceablePerBlock?: number | null;
    };
  };
  rows: AiTelemetryRow[];
};

/**
 * Fired on window after a successful LLM-config save (detail: {provider}). The shell listens and
 * refreshes ctx.llmProvider, so every PageHeader AI lane follows a provider switch at once — a
 * switch to `none` must never leave "AI · ADVISORY" on screen until a reload (contract §16.2).
 */
export const LLM_CHANGED_EVENT = "helix:llm-changed";

export const llm = {
  // Masked config — the api key is NEVER returned (apiKeySet flags whether one is stored).
  getConfig: () => call<LlmConfig>("/config/api/governance/llm/config", "GET"),
  // Persist any subset of the fields (+ optional apiKey; blank/omitted keeps the stored key).
  // On success it signals LLM_CHANGED_EVENT so the shell's provider read can never go stale.
  saveConfig: async (body: Partial<LlmConfig> & { apiKey?: string }, actor: string) => {
    const saved = await call<LlmConfig>("/config/api/governance/llm/config", "PUT", body, actor);
    try {
      window.dispatchEvent(new CustomEvent(LLM_CHANGED_EVENT, { detail: { provider: (saved as any)?.provider ?? null } }));
    } catch { /* no window (tests) — the shell also re-reads on focus */ }
    return saved;
  },
  // Drop every service's cached effective config so a save is live immediately. Best-effort per
  // service — a down service must not fail the fan-out (mirrors governance.invalidateCaches).
  invalidateCaches: () =>
    Promise.allSettled(
      LLM_SERVICES.map((s) => call<any>(`/${s}/api/governance/llm/cache/invalidate`, "POST"))),
  // Fan the per-service usage summaries across the AI services and MERGE into one book-wide view
  // (per-capability rows summed across services). Best-effort: a service that errors is skipped.
  usageSummary: async (): Promise<LlmUsageSummary> => {
    const results = await Promise.allSettled(
      LLM_USAGE_SERVICES.map((s) => call<LlmUsageSummary>(`/${s}/api/llm/usage/summary`, "GET")));
    const merged: LlmUsageSummary = {
      calls: 0, promptTokens: 0, completionTokens: 0, totalTokens: 0,
      configuredCalls: 0, byCapability: [],
      abstainedCalls: 0, quarantinedCalls: 0, egressRefusedCalls: 0, injectionFlaggedCalls: 0,
    };
    const SAFETY: (keyof LlmSafetyCounts)[] = ["abstainedCalls", "quarantinedCalls", "egressRefusedCalls", "injectionFlaggedCalls"];
    const byCap = new Map<string, LlmUsageCapability>();
    for (const r of results) {
      if (r.status !== "fulfilled" || !r.value) continue;
      const s = r.value;
      merged.calls += s.calls ?? 0;
      merged.promptTokens += s.promptTokens ?? 0;
      merged.completionTokens += s.completionTokens ?? 0;
      merged.totalTokens += s.totalTokens ?? 0;
      merged.configuredCalls += s.configuredCalls ?? 0;
      for (const k of SAFETY) merged[k] = (merged[k] ?? 0) + (s[k] ?? 0);
      for (const c of s.byCapability ?? []) {
        const cur = byCap.get(c.capability) ?? {
          capability: c.capability, calls: 0,
          promptTokens: 0, completionTokens: 0, totalTokens: 0, configuredCalls: 0,
          abstainedCalls: 0, quarantinedCalls: 0, egressRefusedCalls: 0, injectionFlaggedCalls: 0,
        };
        cur.calls += c.calls ?? 0;
        cur.promptTokens += c.promptTokens ?? 0;
        cur.completionTokens += c.completionTokens ?? 0;
        cur.totalTokens += c.totalTokens ?? 0;
        cur.configuredCalls += c.configuredCalls ?? 0;
        for (const k of SAFETY) cur[k] = (cur[k] ?? 0) + (c[k] ?? 0);
        byCap.set(c.capability, cur);
      }
    }
    merged.byCapability = [...byCap.values()];
    return merged;
  },
  // Recent LlmUsage rows for a single service (default decision), optionally filtered.
  /** Theme C4: one period across every service's ledger, priced and joined to the human gates (read-only). */
  telemetry: (from: string, to: string, bucket: string) =>
    call<AiTelemetry>(`/decision/api/ai/telemetry?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}&bucket=${encodeURIComponent(bucket)}`, "GET"),
  /** Theme C4 drill-down: one capability's calls in a period, through its own service's ledger (newest first). */
  usageCalls: (gatewayPrefix: string, capability: string, from: string, to: string, outcome?: string) => {
    const q = new URLSearchParams({ capability, from, to, limit: "500" });
    if (outcome) q.set("outcome", outcome);
    return call<LlmUsageRow[]>(`/${gatewayPrefix}/api/llm/usage/calls?${q.toString()}`, "GET");
  },
  usageRecent: (service = "decision", params?: { capability?: string; subjectRef?: string }) => {
    const q = new URLSearchParams();
    if (params?.capability) q.set("capability", params.capability);
    if (params?.subjectRef) q.set("subjectRef", params.subjectRef);
    const qs = q.toString();
    return call<LlmUsageRow[]>(`/${service}/api/llm/usage${qs ? `?${qs}` : ""}`, "GET");
  },
};

// ---- counterparty ----
export const counterparty = {
  list: () => call<any[]>("/counterparty/api/counterparties", "GET"),
  get: (id: number) => call<any>(`/counterparty/api/counterparties/${id}`, "GET"),
  create: (body: any, actor: string) => call<any>("/counterparty/api/counterparties", "POST", body, actor),
  // Create-screen autofill: upload a trade licence / MOA / AOA and get advisory field SUGGESTIONS
  // back (legalName / cin / registrationNo / gstin + detected extras). Nothing is persisted — the
  // human edits the pre-filled form and submits it separately. Multipart real-file path.
  extractDoc: (file: File, declaredType: string | undefined, actor: string) => {
    const form = new FormData();
    form.append("file", file, file.name);
    if (declaredType) form.append("declaredType", declaredType);
    return postForm<any>("/counterparty/api/counterparties/extract-doc", form, actor);
  },
  // Same advisory extraction from pasted document text (JSON path).
  extractDocText: (text: string, declaredType: string | undefined, actor: string) =>
    call<any>("/counterparty/api/counterparties/extract-doc", "POST", { text, declaredType }, actor),
  verifyKyc: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/kyc/verify`, "POST", undefined, actor),
  runScreening: (id: number, actor: string) =>
    call<any[]>(`/counterparty/api/counterparties/${id}/screening/run`, "POST", undefined, actor),
  screening: (id: number) => call<any[]>(`/counterparty/api/counterparties/${id}/screening`, "GET"),
  disposition: (hitId: number, body: any, actor: string) =>
    call<any>(`/counterparty/api/counterparties/screening/${hitId}/disposition`, "POST", body, actor),
  // Record a named-human rationale on a hit (used when no LLM drafted one — no simulated text).
  setRationale: (hitId: number, rationale: string, actor: string) =>
    call<any>(`/counterparty/api/counterparties/screening/${hitId}/rationale`, "POST", { rationale }, actor),
  // Config-driven RISK_FLAG catalogue (label / cddImpact / screening severity+score / blocksKyc).
  // ui-contract: allow optional-read — legacy helper: the risk-flag catalogue is an optional enrichment
  riskFlags: () => call<any[]>("/config/api/masters/RISK_FLAG", "GET").catch(() => []),
  resolveUbo: (id: number, body: any, actor: string) =>
    call<any[]>(`/counterparty/api/counterparties/${id}/ubo`, "POST", body, actor),
  ubo: (id: number) => call<any[]>(`/counterparty/api/counterparties/${id}/ubo`, "GET"),
  // Combined read model: nodes AND edges, so the ownership tree can render on load.
  uboGraph: (id: number) =>
    call<{ nodes: any[]; edges: { parentKey: string; childKey: string; ownershipPct: number }[] }>(
      `/counterparty/api/counterparties/${id}/ubo/graph`, "GET"),
  ingestScreening: (id: number, envelope: any, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/ingest/screening`, "POST", envelope, actor),
  // lifecycle (D9): governed CLOSED transition + deterministic re-KYC sweep
  close: (id: number, body: any, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/close`, "POST", body, actor),
  reKycSweep: (asOf: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/counterparties/rekyc/sweep` + (asOf ? `?asOf=${asOf}` : ""), "POST", undefined, actor),
  // ---- extended borrower profile (deep KYB profile + deterministic completeness gate) ----
  // GET returns { counterpartyId, reference, profile: BorrowerProfileData, completeness: ProfileCompleteness };
  // PUT takes the FULL BorrowerProfileData object and returns the refreshed view.
  profile: (id: number) => call<any>(`/counterparty/api/counterparties/${id}/profile`, "GET"),
  saveProfile: (id: number, data: any, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/profile`, "PUT", data, actor),
};

// ---- advisory borrower-profile prefill suggestions (routed from origination doc-intel) ----
// A confirmed document extraction (KYC / constitution / UBO / bank / bureau / tax) routes its
// parsed borrower-profile fields here as a PENDING, ADVISORY suggestion. The profile tab lists
// these and a named human APPLIES or DISMISSES each — the apply is the audited human gate. The
// authoritative profile write remains the counterparty's own PUT /profile submit. Nothing here
// is a credit figure. `list` returns PENDING only unless `all` is set.
export const profileSuggestions = {
  list: (reference: string, all = false) =>
    call<any[]>(
      `/counterparty/api/counterparties/by-reference/${encodeURIComponent(reference)}/profile/suggestions${all ? "?all=true" : ""}`,
      "GET",
    ),
  apply: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/profile/suggestions/${id}/apply`, "POST", undefined, actor),
  dismiss: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/profile/suggestions/${id}/dismiss`, "POST", undefined, actor),
};

// ---- DMS document store (helix-common /api/documents, auto-exposed on every service) ----
// A real multipart store + list-by-subject, reached here through the counterparty-service route.
// `storeForSubject` uploads one real file (multipart field `file`) tagged with the subject; loop
// it per file for a multi-upload with per-file error isolation. `listForSubject` reads the stored
// StoredDocument metadata rows (filename / contentType / sizeBytes / createdAt / uploadedBy).
export const documents = {
  storeForSubject: (subjectType: string, subjectRef: string, file: File, actor: string) => {
    const form = new FormData();
    form.append("file", file, file.name);
    if (subjectType) form.append("subjectType", subjectType);
    if (subjectRef) form.append("subjectRef", subjectRef);
    return postForm<any>("/counterparty/api/documents/multipart", form, actor);
  },
  listForSubject: (subjectType: string, subjectRef: string) => {
    const q = new URLSearchParams();
    if (subjectType) q.set("subjectType", subjectType);
    if (subjectRef) q.set("subjectRef", subjectRef);
    return call<any[]>(`/counterparty/api/documents?${q.toString()}`, "GET");
  },
};

// ---- E1 document integrity (helix-common /api/documents/*/integrity, on every service's own DMS) ----
// `svc` is the gateway prefix of the service whose store holds the document ("origination" for deal and
// collateral documents, "counterparty" for counterparty documents). Findings are ADVISORY; a named person who
// is not the uploader dispositions one (ACCEPT with a reason, or REJECT_DOCUMENT). A quarantined / rejected
// document is not served. The watermarked copy is a blob URL the caller revokes.
export type IntegritySvc = "origination" | "counterparty" | "decision";
export const integrity = {
  forSubject: (svc: IntegritySvc, subjectRef: string, subjectType?: string) => {
    const q = new URLSearchParams({ subjectRef });
    if (subjectType) q.set("subjectType", subjectType);
    return call<any[]>(`/${svc}/api/documents/integrity?${q.toString()}`, "GET");
  },
  byIds: (svc: IntegritySvc, ids: number[]) =>
    ids.length === 0 ? Promise.resolve([] as any[])
      : call<any[]>(`/${svc}/api/documents/integrity?ids=${ids.join(",")}`, "GET"),
  report: (svc: IntegritySvc, storedId: number) => call<any>(`/${svc}/api/documents/${storedId}/integrity`, "GET"),
  gaps: (svc: IntegritySvc, subjectRef: string, subjectType?: string, asOf?: string) => {
    const q = new URLSearchParams({ subjectRef });
    if (subjectType) q.set("subjectType", subjectType);
    if (asOf) q.set("asOf", asOf);
    return call<any>(`/${svc}/api/documents/integrity/gaps?${q.toString()}`, "GET");
  },
  providers: (svc: IntegritySvc) => call<any>(`/${svc}/api/documents/integrity/providers`, "GET"),
  disposition: (svc: IntegritySvc, findingId: number, decision: "ACCEPT" | "REJECT_DOCUMENT", reason: string, actor: string) =>
    call<any>(`/${svc}/api/documents/integrity/findings/${findingId}/disposition`, "POST", { decision, reason }, actor),
  /** A blob URL of the stored document (`watermarked`: the controlled copy of a PDF). The caller revokes it. */
  fileUrl: async (svc: IntegritySvc, storedId: number, actor: string, watermarked: boolean): Promise<string> => {
    const headers: Record<string, string> = {};
    if (actor) headers["X-Actor"] = actor;
    { const t = currentToken(); if (t) headers["Authorization"] = "Bearer " + t; }
    const res = await fetch(`${GATEWAY}/${svc}/api/documents/${storedId}${watermarked ? "/watermarked" : ""}`, { headers });
    if (!res.ok) fail(res.status, errorMessageFrom(res.status, res.statusText, await res.text()));
    return URL.createObjectURL(await res.blob());
  },
  /** Store one file on a service's DMS against a subject (collateral documents: origination, subject Collateral). */
  store: (svc: IntegritySvc, subjectType: string, subjectRef: string, file: File, actor: string) => {
    const form = new FormData();
    form.append("file", file, file.name);
    form.append("subjectType", subjectType);
    form.append("subjectRef", subjectRef);
    return postForm<any>(`/${svc}/api/documents/multipart`, form, actor);
  },
  list: (svc: IntegritySvc, subjectType: string, subjectRef: string) =>
    call<any[]>(`/${svc}/api/documents?${new URLSearchParams({ subjectType, subjectRef }).toString()}`, "GET"),
};

// ---- F1 policy and circular library (decision-service /api/policy-library) ----
// Versioned policies and circulars, published by a second governor (policy-library-govern). Questions are
// answered ONLY from published, in-force documents: DRAFTED (every sentence cites a retrieved passage),
// PASSAGES_ONLY (no model / capability off / answer withheld) or ABSTAINED. Advisory; nothing moves a figure.
export const policyLibrary = {
  status: (actor: string) => call<any>("/decision/api/policy-library/status", "GET", undefined, actor),
  list: (asOf?: string) => call<any[]>(`/decision/api/policy-library/documents${asOf ? `?asOf=${asOf}` : ""}`, "GET"),
  get: (id: number) => call<any>(`/decision/api/policy-library/documents/${id}`, "GET"),
  passages: (id: number) => call<any[]>(`/decision/api/policy-library/documents/${id}/passages`, "GET"),
  upload: (meta: Record<string, string>, file: File, actor: string) => {
    const form = new FormData();
    form.append("file", file, file.name);
    for (const [k, v] of Object.entries(meta)) if (v) form.append(k, v);
    return postForm<any>("/decision/api/policy-library/documents", form, actor);
  },
  publish: (id: number, note: string, actor: string) =>
    call<any>(`/decision/api/policy-library/documents/${id}/publish`, "POST", { note }, actor),
  reject: (id: number, reason: string, actor: string) =>
    call<any>(`/decision/api/policy-library/documents/${id}/reject`, "POST", { reason }, actor),
  ask: (question: string, asOf: string | undefined, actor: string) =>
    call<any>("/decision/api/policy-library/ask", "POST", { question, asOf: asOf || undefined }, actor),
  answers: (askedBy?: string) =>
    call<any[]>(`/decision/api/policy-library/answers${askedBy ? `?askedBy=${encodeURIComponent(askedBy)}` : ""}`, "GET"),
  policyItems: (country: string, actor: string) =>
    call<any>(`/decision/api/policy-library/policy-items?country=${encodeURIComponent(country)}`, "GET", undefined, actor),
  /** The version's file as a blob URL (an <iframe> cannot send X-Actor). The caller revokes it. */
  fileUrl: async (id: number, actor: string): Promise<string> => {
    const headers: Record<string, string> = {};
    if (actor) headers["X-Actor"] = actor;
    { const t = currentToken(); if (t) headers["Authorization"] = "Bearer " + t; }
    const res = await fetch(`${GATEWAY}/decision/api/policy-library/documents/${id}/file`, { headers });
    if (!res.ok) fail(res.status, errorMessageFrom(res.status, res.statusText, await res.text()));
    return URL.createObjectURL(await res.blob());
  },
};

// ---- decision memory (F2): search, precedents, related entities, analytics, cited questions — within the reader's scope ----
export type MemoryFilters = {
  q?: string; kind?: string; outcome?: string; segment?: string; sector?: string; grade?: string; authority?: string;
  requestType?: string; counterpartyRef?: string; from?: string; to?: string; minAmount?: string; maxAmount?: string;
  currency?: string; limit?: number;
};
const memoryQuery = (f: Record<string, unknown>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(f)) if (v !== undefined && v !== null && String(v).trim() !== "") p.set(k, String(v).trim());
  const s = p.toString();
  return s ? `?${s}` : "";
};
export const decisionMemory = {
  status: (actor: string) => call<any>("/decision/api/decision-memory/status", "GET", undefined, actor),
  reindex: (full: boolean, actor: string) => call<any>(`/decision/api/decision-memory/index?full=${full}`, "POST", undefined, actor),
  search: (f: MemoryFilters, actor: string) => call<any>(`/decision/api/decision-memory/search${memoryQuery(f)}`, "GET", undefined, actor),
  entry: (key: string, actor: string) => call<any>(`/decision/api/decision-memory/entries/${encodeURIComponent(key)}`, "GET", undefined, actor),
  related: (counterpartyRef: string, actor: string) =>
    call<any>(`/decision/api/decision-memory/related${memoryQuery({ counterpartyRef })}`, "GET", undefined, actor),
  precedents: (ref: string, actor: string) => call<any>(`/decision/api/decision-memory/precedents/${encodeURIComponent(ref)}`, "GET", undefined, actor),
  analytics: (f: { from?: string; to?: string; period?: string; segment?: string; authority?: string }, actor: string) =>
    call<any>(`/decision/api/decision-memory/analytics${memoryQuery(f)}`, "GET", undefined, actor),
  narrative: (f: { from?: string; to?: string; period?: string; segment?: string; authority?: string }, actor: string) =>
    call<any>("/decision/api/decision-memory/analytics/narrative", "POST", f, actor),
  ask: (question: string, f: MemoryFilters, actor: string) =>
    call<any>("/decision/api/decision-memory/ask", "POST", { ...f, question, q: undefined, limit: undefined }, actor),
  answers: (actor: string) => call<any[]>("/decision/api/decision-memory/answers", "GET", undefined, actor),
};

// ---- company and industry intelligence (F3): assembled from what Helix holds; NOT STATED where it holds nothing ----
export const companyIntel = {
  profile: (cpRef: string, actor: string) => call<any>(`/decision/api/company-intel/${encodeURIComponent(cpRef)}`, "GET", undefined, actor),
  industry: (sector: string, jurisdiction: string | undefined, segment: string | undefined, actor: string) =>
    call<any>(`/decision/api/company-intel/industry/${encodeURIComponent(sector)}${memoryQuery({ jurisdiction, segment })}`, "GET", undefined, actor),
  narrative: (cpRef: string, includeIndustry: boolean, actor: string) =>
    call<any>(`/decision/api/company-intel/${encodeURIComponent(cpRef)}/narrative?includeIndustry=${includeIndustry}`, "POST", undefined, actor),
  narratives: (cpRef: string, actor: string) =>
    call<any[]>(`/decision/api/company-intel/${encodeURIComponent(cpRef)}/narratives`, "GET", undefined, actor),
  review: (id: number, decision: "CONFIRM" | "REJECT", note: string, actor: string) =>
    call<any>(`/decision/api/company-intel/narratives/${id}/review`, "POST", { decision, note }, actor),
};

// ---- book-level RM next-best-action (F4): deterministic, governed scoring; never contacts anyone ----
export const opportunities = {
  policy: () => call<any>("/decision/api/opportunities/policy", "GET"),
  book: (rm: string | undefined, actor: string) => call<any>(`/decision/api/opportunities/book${memoryQuery({ rm })}`, "GET", undefined, actor),
  /** U3b: the read-only unit book (a person holding opportunity-own-unit; shipped with no role). */
  unitBook: (actor: string) => call<any>("/decision/api/opportunities/unit-book", "GET", undefined, actor),
  act: (body: { counterpartyRef: string; opportunityType: string; action: "TAKEN" | "DISMISSED"; reason: string }, actor: string) =>
    call<any>("/decision/api/opportunities/actions", "POST", body, actor),
  actions: (rm: string | undefined, actor: string) => call<any[]>(`/decision/api/opportunities/actions${memoryQuery({ rm })}`, "GET", undefined, actor),
  convert: (id: number, applicationReference: string, note: string, actor: string) =>
    call<any>(`/decision/api/opportunities/actions/${id}/convert`, "POST", { applicationReference, note }, actor),
  leads: (rm: string | undefined, actor: string) => call<any>(`/decision/api/opportunities/leads${memoryQuery({ rm })}`, "GET", undefined, actor),
  proposeLead: (body: { sourceCounterpartyRef: string; leadName: string; relation: string; note?: string }, actor: string) =>
    call<any>("/decision/api/opportunities/leads", "POST", body, actor),
  decideLead: (id: number, approve: boolean, note: string, actor: string) =>
    call<any>(`/decision/api/opportunities/leads/${id}/decision`, "POST", { approve, note }, actor),
};

// ---- D3: the external data connector hub (counterparty-service; GSTN / AA land in origination-service) ----
// Every provider is a governed EXTERNAL_DATA_PROVIDER record (maker-checker; Master Data) whose host must also be
// on the DATA egress allow-list. A domain that could not be read is NOT_STATED, never an empty "clean" list.
export const externalData = {
  domains: () => call<any[]>("/counterparty/api/external-data/domains", "GET"),
  providers: () => call<any[]>("/counterparty/api/external-data/providers", "GET"),
  routing: () => call<any[]>("/counterparty/api/external-data/routing", "GET"),
  usage: () => call<any>("/counterparty/api/external-data/usage", "GET"),
  // U3 lane e: the closed wire-mapping catalogue (read-only; a provider record selects one by code).
  wireMappings: () => call<any[]>("/counterparty/api/external-data/wire-mappings", "GET"),
  freshness: (asOf?: string) => call<any>(`/counterparty/api/external-data/freshness${asOf ? `?asOf=${asOf}` : ""}`, "GET"),
  calls: (q: { providerCode?: string; counterpartyRef?: string } = {}) => {
    const p = new URLSearchParams();
    if (q.providerCode) p.set("providerCode", q.providerCode);
    if (q.counterpartyRef) p.set("counterpartyRef", q.counterpartyRef);
    const s = p.toString();
    return call<any[]>(`/counterparty/api/external-data/calls${s ? `?${s}` : ""}`, "GET");
  },
  overrides: () => call<any[]>("/counterparty/api/external-data/quota/overrides", "GET"),
  grantOverride: (providerCode: string, extraCalls: number, reason: string, actor: string) =>
    call<any>("/counterparty/api/external-data/quota/overrides", "POST", { providerCode, extraCalls, reason }, actor),
  counterparty: (id: number, asOf?: string) =>
    call<any>(`/counterparty/api/external-data/counterparties/${id}${asOf ? `?asOf=${asOf}` : ""}`, "GET"),
  history: (id: number, domain?: string) =>
    call<any[]>(`/counterparty/api/external-data/counterparties/${id}/history${domain ? `?domain=${domain}` : ""}`, "GET"),
  /** Counterparty-owned domains (MCA, CIBIL, CRILC, LITIGATION, RATING, NEWS, and the configured Theme U domains).
   *  `identifiers` carries a domain's request-entered identifiers (e.g. a Bahrain CPR), keyed by the governed key. */
  fetch: (id: number, domain: string, body: { force?: boolean; providerCode?: string; identifiers?: Record<string, string> },
    actor: string) =>
    call<any>(`/counterparty/api/external-data/counterparties/${id}/${domain}/fetch`, "POST", body, actor),
  /** GSTN / AA land beside the spread, in origination-service (AA only inside a registered live consent, named by
   *  `consentRef`; `fiTypes` / `dataFrom` / `dataTo` may narrow it, never widen it). */
  fetchFinancial: (cpRef: string, domain: string, body: { force?: boolean; consentHandle?: string; applicationRef?: string;
    consentRef?: string; fiTypes?: string[]; dataFrom?: string; dataTo?: string },
    actor: string) =>
    call<any>(`/origination/api/external-data/counterparties/${encodeURIComponent(cpRef)}/${domain}/fetch`, "POST", body, actor),
};

// ---- Week U3 (lane d): Account Aggregator consents (counterparty-service /api/aa-consents) ----
// A registered consent is the only door to an AA fetch. Registering and moving one is a named person holding
// aa-consent-manage, with a reason for a move; the customer's AA handle is never returned in clear (masked only).
export const aaConsents = {
  list: (counterpartyRef: string, actor: string) =>
    call<any[]>(`/counterparty/api/aa-consents?counterpartyRef=${encodeURIComponent(counterpartyRef)}`, "GET", undefined, actor),
  read: (ref: string, actor: string) =>
    call<any>(`/counterparty/api/aa-consents/${encodeURIComponent(ref)}`, "GET", undefined, actor),
  register: (body: {
    counterpartyRef: string; aaProviderCode: string; consentHandle: string; customerHandle: string; purposeCode: string;
    fiTypes: string[]; dataFrom: string; dataTo: string; consentStart: string; consentExpiry: string; fetchType: string;
    frequency?: { unit: string; value: number }; consentRecordKey: string;
  }, actor: string) => call<any>("/counterparty/api/aa-consents", "POST", body, actor),
  pause: (ref: string, reason: string, actor: string) =>
    call<any>(`/counterparty/api/aa-consents/${encodeURIComponent(ref)}/pause`, "POST", { reason }, actor),
  resume: (ref: string, reason: string, actor: string) =>
    call<any>(`/counterparty/api/aa-consents/${encodeURIComponent(ref)}/resume`, "POST", { reason }, actor),
  revoke: (ref: string, reason: string, actor: string) =>
    call<any>(`/counterparty/api/aa-consents/${encodeURIComponent(ref)}/revoke`, "POST", { reason }, actor),
};

// ---- Theme P: individuals (counterparty-service /api/individuals) ----
// A person's reads need a named PERSON (X-Actor); the national ID is never returned in clear (the server masks it), and
// the date of birth only to a holder of individual-maintain / individual-idv-verify. ID&V is deterministic: a document
// check or the registry's answer, decided by a person other than its recorder.
export const individuals = {
  read: (ref: string, actor: string) => call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}`, "GET", undefined, actor),
  register: (body: any, actor: string) => call<any>("/counterparty/api/individuals", "POST", body, actor),
  correct: (ref: string, body: any, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}`, "PUT", body, actor),
  forCounterparty: (cpId: number, actor: string) =>
    call<any[]>(`/counterparty/api/counterparties/${cpId}/individuals`, "GET", undefined, actor),
  link: (cpId: number, body: { individualRef: string; role: string; designation?: string; uboNodeKey?: string; applicationRef?: string },
    actor: string) => call<any>(`/counterparty/api/counterparties/${cpId}/individuals`, "POST", body, actor),
  endRole: (cpId: number, roleId: number, reason: string, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${cpId}/individuals/roles/${roleId}/end`, "POST", { reason }, actor),
  idvHistory: (ref: string, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}/idv`, "GET", undefined, actor),
  idvManual: (ref: string, documentId: number, documentKind: string, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}/idv/manual`, "POST", { documentId, documentKind }, actor),
  idvOnline: (ref: string, counterpartyId: number, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}/idv/online`, "POST", { counterpartyId }, actor),
  idvDecide: (ref: string, checkId: number, verdict: "verify" | "reject", reason: string, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}/idv/${checkId}/${verdict}`, "POST", { reason }, actor),
  // Theme P week 4: the KYC sign-off people gate's own verdict, and the people other screens already name (absorption)
  kycReadiness: (cpId: number, actor: string) =>
    call<any>(`/counterparty/api/individuals/kyc-readiness?counterpartyId=${cpId}`, "GET", undefined, actor),
  candidates: (cpId: number, actor: string) =>
    call<any>(`/counterparty/api/individuals/candidates?counterpartyId=${cpId}`, "GET", undefined, actor),
  absorb: (body: { counterpartyId: number; sourceKind: string; sourceKey: string; individualRef: string; role: string;
    designation?: string; uboNodeKey?: string; applicationRef?: string }, actor: string) =>
    call<any>("/counterparty/api/individuals/candidates/absorb", "POST", body, actor),
  dismissCandidate: (body: { counterpartyId: number; sourceKind: string; sourceKey: string; reason: string }, actor: string) =>
    call<any>("/counterparty/api/individuals/candidates/dismiss", "POST", body, actor),
  reopenCandidate: (body: { counterpartyId: number; sourceKind: string; sourceKey: string; reason: string }, actor: string) =>
    call<any>("/counterparty/api/individuals/candidates/reopen", "POST", body, actor),
  // Theme P week 4 (P2a): per-person screening through the policy's governed SCREENING domain (one counterparty each)
  screening: (ref: string, cpId: number, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}/screening?counterpartyId=${cpId}`, "GET", undefined, actor),
  screen: (ref: string, cpId: number, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}/screening`, "POST", { counterpartyId: cpId }, actor),
  // Theme P week 4 (P2c): the EAD of active exposures the person is connected to, per group, never added across groups
  exposure: (ref: string, actor: string) =>
    call<any>(`/counterparty/api/individuals/${encodeURIComponent(ref)}/exposure`, "GET", undefined, actor),
};

// ---- E2: third-party report intelligence (origination-service) ----
// Findings carry their page and verbatim quote; a model finding is kept only when its quote is on its page. A
// person other than the analyst confirms or rejects; only a confirmed other-lender facility creates a record row.
export const thirdPartyReports = {
  list: (ref: string) => call<any[]>(`/origination/api/applications/${ref}/third-party-reports`, "GET"),
  candidates: (ref: string) => call<any>(`/origination/api/applications/${ref}/third-party-reports/candidates`, "GET"),
  analyse: (ref: string, body: { documentId?: number; storedDocumentId?: number; reportKind?: string; collateralId?: number;
    reanalyse?: boolean }, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/third-party-reports`, "POST", body, actor),
  get: (id: number) => call<any>(`/origination/api/third-party-reports/${id}`, "GET"),
  comparisons: (ref: string, collateralId?: number) =>
    call<any>(`/origination/api/applications/${ref}/third-party-reports/comparisons${collateralId ? `?collateralId=${collateralId}` : ""}`, "GET"),
  observations: (ref: string, collateralId?: number) =>
    call<any[]>(`/origination/api/applications/${ref}/third-party-reports/observations${collateralId ? `?collateralId=${collateralId}` : ""}`, "GET"),
  raise: (ref: string, body: { observation: string; severity: string; collateralId?: number }, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/third-party-reports/observations`, "POST", body, actor),
  exposures: (ref: string) => call<any[]>(`/origination/api/applications/${ref}/other-lender-exposures`, "GET"),
  forCollateral: (collateralId: number) => call<any>(`/origination/api/third-party-reports/by-collateral/${collateralId}`, "GET"),
  confirm: (findingId: number, note: string, actor: string) =>
    call<any>(`/origination/api/third-party-reports/findings/${findingId}/confirm`, "POST", { note }, actor),
  reject: (findingId: number, reason: string, actor: string) =>
    call<any>(`/origination/api/third-party-reports/findings/${findingId}/reject`, "POST", { reason }, actor),
  respond: (id: number, response: string, actor: string) =>
    call<any>(`/origination/api/third-party-reports/observations/${id}/respond`, "POST", { response }, actor),
  close: (id: number, note: string, actor: string) =>
    call<any>(`/origination/api/third-party-reports/observations/${id}/close`, "POST", { note }, actor),
  sendBack: (id: number, note: string, actor: string) =>
    call<any>(`/origination/api/third-party-reports/observations/${id}/send-back`, "POST", { note }, actor),
};

// ---- inbound source-system auto data fetch (credit bureau + CRM) ----
// Simulated PULLs by default (no external system needed). Every pulled record carries
// provenance (source / vendor / retrieved-at) and is flagged advisory — an INPUT that
// NEVER moves an authoritative figure. `latestBureau` / `latestCrm` return 404 when
// nothing has been pulled yet, so callers should `.catch(() => null)` for empty state.
export const sourceIngest = {
  pullBureau: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/ingest/bureau/pull`, "POST", undefined, actor),
  pullCrm: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/ingest/crm/pull`, "POST", undefined, actor),
  latestBureau: (id: number) => call<any>(`/counterparty/api/counterparties/${id}/bureau`, "GET"),
  latestCrm: (id: number) => call<any>(`/counterparty/api/counterparties/${id}/crm`, "GET"),
};

// ---- origination ----
export const origination = {
  list: () => call<any[]>("/origination/api/applications", "GET"),
  /** U3b: the deals booked in the reader's org unit (a person holding deal-list-own-unit; shipped with no role). */
  inUnit: (actor: string) => call<any>("/origination/api/applications/in-unit", "GET", undefined, actor),
  get: (ref: string) => call<any>(`/origination/api/applications/${ref}`, "GET"),
  create: (body: any, actor: string) => call<any>("/origination/api/applications", "POST", body, actor),
  /** H.1 eligibility: append-only assessments under the governed ELIGIBILITY_POLICY (deterministic). */
  eligibility: (ref: string) => call<EligibilityRead>(`/origination/api/applications/${ref}/eligibility`, "GET"),
  evaluateEligibility: (ref: string, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/eligibility/evaluate`, "POST", undefined, actor),
  overrideEligibility: (ref: string, id: number, reason: string, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/eligibility/${id}/override`, "POST", { reason }, actor),
  // The status of record is DERIVED from the decision of record (LIFECYCLE-PLAN §2): the only status a person
  // may type is WITHDRAWN (origination's PATCH runs WITHDRAW_ONLY by default; 409 STATUS_IS_DERIVED otherwise).
  withdraw: (ref: string, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/status`, "PATCH", { status: "WITHDRAWN" }, actor),
  /** Origination's own lifecycle verdict (GET /lifecycle): the status of record, its basis and the derived status. */
  lifecycle: (ref: string) => call<ApplicationLifecycle>(`/origination/api/applications/${ref}/lifecycle`, "GET"),
  uploadDoc: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/documents`, "POST", body, actor),
  // REAL file upload: sends the actual bytes as multipart/form-data. The server stores them in the
  // DMS, extracts the document's real text (PDFBox / UTF-8 / OCR) and classifies from content.
  uploadDocumentFile: (ref: string, file: File, declaredType: string | undefined, actor: string) => {
    const form = new FormData();
    form.append("file", file, file.name);
    if (declaredType) form.append("declaredType", declaredType);
    return postForm<any>(`/origination/api/applications/${ref}/documents/upload`, form, actor);
  },
  docs: (ref: string) => call<any[]>(`/origination/api/applications/${ref}/documents`, "GET"),
  spread: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/spread`, "POST", body, actor),
  override: (cellId: number, body: any, actor: string) =>
    call<any>(`/origination/api/applications/spread/cells/${cellId}/override`, "PATCH", body, actor),
  confirmSpread: (ref: string, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/spread/confirm`, "POST", undefined, actor),
  // AI-EXTRACT -> GRID -> HUMAN-CONFIRM: pre-fill a DRAFT spread from a CONFIRMED doc extraction
  // (body optional: {extractionId?, periodLabel?, gaap?, currency?, note?}). Never auto-confirms.
  spreadFromExtraction: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/spread/from-extraction`, "POST", body, actor),
  analysis: (ref: string) => call<any>(`/origination/api/applications/${ref}/analysis`, "GET"),
  envelope: (ref: string) => call<any>(`/origination/api/applications/${ref}/envelope`, "GET"),
  facilities: (ref: string) => call<any[]>(`/origination/api/applications/${ref}/facilities`, "GET"),
  facilityViews: (ref: string) => call<any[]>(`/origination/api/applications/${ref}/facilities/view`, "GET"),
  addFacility: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/facilities`, "POST", body, actor),
  // Edit a proposed facility in place (pre-sanction only; primary facility not editable).
  updateFacility: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/applications/facilities/${id}`, "PATCH", body, actor),
  removeFacility: (id: number, actor: string) =>
    call<any>(`/origination/api/applications/facilities/${id}`, "DELETE", undefined, actor),
  sublimits: (facilityId: number) => call<any[]>(`/origination/api/applications/facilities/${facilityId}/sublimits`, "GET"),
  addSublimit: (facilityId: number, body: any, actor: string) =>
    call<any>(`/origination/api/applications/facilities/${facilityId}/sublimits`, "POST", body, actor),
  // Edit a sublimit in place (pre-sanction only); parent facility cap re-checked server-side.
  updateSublimit: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/applications/sublimits/${id}`, "PATCH", body, actor),
  removeSublimit: (id: number, actor: string) =>
    call<any>(`/origination/api/applications/sublimits/${id}`, "DELETE", undefined, actor),
  collaterals: (ref: string) => call<any[]>(`/origination/api/applications/${ref}/collaterals`, "GET"),
  addCollateral: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/collaterals`, "POST", body, actor),
  // Edit a collateral's descriptive fields in place (pre-sanction only). Market value changes
  // route through the collateral-intel revalue -> review gate, NOT here.
  updateCollateral: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/applications/collaterals/${id}`, "PATCH", body, actor),
  removeCollateral: (id: number, actor: string) =>
    call<any>(`/origination/api/applications/collaterals/${id}`, "DELETE", undefined, actor),
  perfectCollateral: (id: number, actor: string) =>
    call<any>(`/origination/api/applications/collaterals/${id}/perfect`, "POST", undefined, actor),
  // collateral intelligence: extraction + LTV revaluation + charge-Excel
  colExtract: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-intel/${ref}/extract`, "POST", body, actor),
  // AI-EXTRACT from a REAL uploaded collateral document: upload the file (DMS store + PDFBox/UTF-8/OCR
  // text extraction, creating a first-class Document that also appears in the deal's document list),
  // then run collateral extraction over that document's text. Stays a SUGGESTED advisory — confirm
  // materialises the Collateral (human gate). documentKind stays a manual pick.
  colUploadAndExtract: async (ref: string, file: File, documentKind: string, actor: string) => {
    const doc = await origination.uploadDocumentFile(ref, file, undefined, actor);
    const extraction = await origination.colExtract(ref, { documentKind, documentId: doc.id }, actor);
    return { doc, extraction };
  },
  colExtractions: (ref: string) =>
    call<any[]>(`/origination/api/collateral-intel/${ref}/extractions`, "GET"),
  colConfirm: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-intel/extractions/${id}/confirm`, "POST", body, actor),
  colReject: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-intel/extractions/${id}/reject`, "POST", body, actor),
  colRevalue: (collateralId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-intel/collaterals/${collateralId}/revalue`, "POST", body, actor),
  colReviewRevaluation: (revaluationId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-intel/revaluations/${revaluationId}/review`, "POST", body, actor),
  colRevaluations: (ref: string) =>
    call<any[]>(`/origination/api/collateral-intel/${ref}/revaluations`, "GET"),
  chargeExcelUrl: (ref: string) =>
    `/origination/api/collateral-intel/${ref}/charge-excel`,
  /** [UI foundation] Bind a holding to a market instrument (ISIN / ticker / commodity code). */
  colBindInstrument: (collateralId: number, body: { instrumentRef: string; quantity?: number }, actor: string) =>
    call<any>(`/origination/api/collateral-intel/collaterals/${collateralId}/instrument`, "POST", body, actor),
};

// ---- config-driven dynamic screen behaviour (FIELD_POLICY, helix-common auto-exposed) ----
// A form fetches its field specs once (label/help overrides + conditional visibility/required).
// Server-side enforcement is authoritative; this read only drives the UI convenience layer.
export const fieldPolicy = {
  get: (formKey: string) =>
    call<{ formKey: string; fields: any[] }>(`/origination/api/field-policy/${formKey}`, "GET"),
};

// ---- field-level access control (FIELD_ACCESS, helix-common auto-exposed; U9) ----
// Field -> READ|WRITE|HIDDEN for a form + role. DEFAULT-PERMISSIVE: an unmapped form/role
// returns an empty map = full access. Read via workflow-service (has config-service.base-url,
// so the FieldAccessService bean is live there); server-side enforce() is the real gate.
export const fieldAccess = {
  get: (formKey: string, role?: string) =>
    call<{ formKey: string; role: string | null; fields: Record<string, string> }>(
      `/workflow/api/field-access/${encodeURIComponent(formKey)}${role ? `?role=${encodeURIComponent(role)}` : ""}`,
      "GET",
    ),
};

// ---- risk ----
export const risk = {
  summary: (ref: string) => call<any>(`/risk/api/risk/${ref}`, "GET"),
  rate: (ref: string, actor: string) => call<any>(`/risk/api/risk/${ref}/rate`, "POST", undefined, actor),
  overrideRating: (ref: string, body: any, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/rating/override`, "POST", body, actor),
  confirmRating: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/rating/confirm`, "POST", undefined, actor),
  capital: (ref: string, actor: string) => call<any>(`/risk/api/risk/${ref}/capital`, "POST", undefined, actor),
  explainCapital: (ref: string) => call<any>(`/risk/api/risk/${ref}/capital/explain`, "GET"),
  pricing: (ref: string, actor: string) => call<any>(`/risk/api/risk/${ref}/pricing`, "POST", undefined, actor),
  // A named person accepts the price of record (D-L2 (d)): records acceptedBy / acceptedAt on that pricing row, moves
  // no figure. `pricingId` is the row the person reviewed (409 PRICING_SUPERSEDED when a re-price replaced it).
  acceptPricing: (ref: string, pricingId: number | undefined, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/pricing/accept`, "POST", pricingId != null ? { pricingId } : undefined, actor),
  overrideStats: (segment: string) => call<any>(`/risk/api/risk/override-stats?segment=${segment}`, "GET"),
  // ---- advisory overlays (non-binding) ----
  assessRag: (ref: string, actor: string) => call<any>(`/risk/api/risk/${ref}/rag`, "POST", undefined, actor),
  ragHistory: (ref: string) => call<any[]>(`/risk/api/risk/${ref}/rag`, "GET"),
  macroImpact: (ref: string, body: any, actor: string) => call<any>(`/risk/api/risk/${ref}/macro-impact`, "POST", body, actor),
  macroHistory: (ref: string) => call<any[]>(`/risk/api/risk/${ref}/macro-impact`, "GET"),
  // ---- configurable, parameter-routed scoring approval (gate, not a figure change) ----
  scoringApproval: (ref: string) => call<any>(`/risk/api/risk/${ref}/scoring-approval`, "GET"),
  // Read-only, NON-persisting: simulate the SCORING_APPROVAL_POLICY routing for hypothetical
  // params (exposure/grade/overrideNotches/overridden/segment/jurisdiction/scoreBand). Evaluates
  // the ACTIVE policy via the same engine the rating path uses; no rating is read or mutated.
  simulateScoringApproval: (body: {
    exposure?: number; grade?: string; overrideNotches?: number; overridden?: boolean;
    segment?: string; jurisdiction?: string; scoreBand?: string;
  }) => call<{ matchedRuleId: string; requireApproval: boolean; requiredAuthority: string | null }>(
    "/risk/api/risk/scoring-approval/simulate", "POST", body),
  // ---- [C1b] appended: rating trail (read-only rating history for the Risk Lab trail panel).
  // Backed by risk-service GET /api/risk/{ref}/rating/trail (delivered by unit C1a). Callers must
  // tolerate a 404/500 while that endpoint is absent — see RiskLab's RatingTrail panel.
  ratingTrail: (ref: string) => call<any>(`/risk/api/risk/${ref}/rating/trail`, "GET"),
  // ---- [C1b] end
  // ---- roadmap D1: the bank's own rating system (rating of record when the jurisdiction says EXTERNAL_OF_RECORD).
  // Helix's own rating row, whatever the mode (the challenger when the bank system's grade is of record).
  helixRating: (ref: string) => call<any>(`/risk/api/risk/${ref}/rating`, "GET"),
  ratingOfRecord: (ref: string) => call<any>(`/risk/api/risk/${ref}/rating-of-record`, "GET"),
  externalReadiness: (ref: string) => call<any>(`/risk/api/risk/${ref}/external-rating/readiness`, "GET"),
  externalRequest: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/external-rating/request`, "POST", undefined, actor),
  externalRequests: (ref: string) => call<any[]>(`/risk/api/risk/${ref}/external-rating/requests`, "GET"),
  proposeExternal: (ref: string, body: { kind: string; proposedGrade?: string; reasonCode: string; reason: string },
                    actor: string) =>
    call<any>(`/risk/api/risk/${ref}/external-rating/authorisations`, "POST", body, actor),
  decideExternal: (id: number, approve: boolean, note: string | undefined, actor: string) =>
    call<any>(`/risk/api/risk/external-rating/authorisations/${id}/decision`, "POST", { approve, note }, actor),
  externalMigration: (counterpartyRef?: string) =>
    call<any>("/risk/api/risk/external-ratings/migration"
      + (counterpartyRef ? `?counterpartyRef=${encodeURIComponent(counterpartyRef)}` : ""), "GET"),
};

// ---- independent risk note (risk-function opinion record; advisory, own lifecycle) ----
export const riskNotes = {
  list: (subjectRef?: string) =>
    call<any[]>(`/risk/api/risk-notes${subjectRef ? `?subjectRef=${encodeURIComponent(subjectRef)}` : ""}`, "GET"),
  get: (ref: string) => call<any>(`/risk/api/risk-notes/${ref}`, "GET"),
  create: (body: { subjectRef: string; sections?: Record<string, string>; recommendedAction?: string }, actor: string) =>
    call<any>("/risk/api/risk-notes", "POST", body, actor),
  updateSections: (
    ref: string,
    body: { sections?: Record<string, string>; aiDraft?: boolean; recommendedAction?: string },
    actor: string,
  ) => call<any>(`/risk/api/risk-notes/${ref}/sections`, "PUT", body, actor),
  submit: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk-notes/${ref}/submit`, "POST", undefined, actor),
  review: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk-notes/${ref}/review`, "POST", undefined, actor),
  approve: (ref: string, note: string | undefined, actor: string) =>
    call<any>(`/risk/api/risk-notes/${ref}/approve`, "POST", { note }, actor),
  reject: (ref: string, reason: string, actor: string) =>
    call<any>(`/risk/api/risk-notes/${ref}/reject`, "POST", { reason }, actor),
  reassign: (ref: string, toActor: string, actor: string) =>
    call<any>(`/risk/api/risk-notes/${ref}/reassign`, "POST", { toActor }, actor),
  reverse: (ref: string, reason: string, actor: string) =>
    call<any>(`/risk/api/risk-notes/${ref}/reverse`, "POST", { reason }, actor),
};

// ---- configurable scoring-model engine (sections of typed questions; advisory composite) ----
export const models = {
  render: (ref: string) => call<any>(`/risk/api/risk/${ref}/model`, "GET"),
  resolve: (ref: string, actor: string, sector?: string) =>
    call<any>(`/risk/api/risk/${ref}/model/resolve${sector ? `?sector=${encodeURIComponent(sector)}` : ""}`,
              "POST", undefined, actor),
  answer: (ref: string, answers: any[], actor: string) =>
    call<any>(`/risk/api/risk/${ref}/model/answer`, "POST", { answers }, actor),
  suggest: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/model/suggest`, "POST", undefined, actor),
  // The named-human gate on the AI pre-fill. A suggested value is a RECOMMENDATION: it is not
  // scored and the composite stays withheld until a human adopts it here (or discards it).
  adopt: (ref: string, questionKeys: string[], actor: string) =>
    call<any>(`/risk/api/risk/${ref}/model/adopt`, "POST", { questionKeys }, actor),
  discard: (ref: string, questionKeys: string[], reason: string, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/model/discard`, "POST", { questionKeys, reason }, actor),
  confirm: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/model/confirm`, "POST", undefined, actor),
  // resolve a definition by selector (config-service), for the builder's preview/test
  resolveDefinition: (jurisdiction?: string, sector?: string, segment?: string) => {
    const q = new URLSearchParams();
    if (jurisdiction) q.set("jurisdiction", jurisdiction);
    if (sector) q.set("sector", sector);
    if (segment) q.set("segment", segment);
    return call<any>(`/config/api/models/resolve?${q.toString()}`, "GET");
  },
};

// ---- specialised deal structures (CP variants) ----
export const structure = {
  get: (ref: string) => call<any>(`/origination/api/applications/${ref}/structure`, "GET"),
  set: (ref: string, body: any, actor: string) => call<any>(`/origination/api/applications/${ref}/structure`, "POST", body, actor),
  addParticipant: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/structure/participants`, "POST", body, actor),
  removeParticipant: (id: number, actor: string) =>
    call<any>(`/origination/api/applications/structure/participants/${id}`, "DELETE", undefined, actor),
  copyFrom: (ref: string, sourceRef: string, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/structure/copy-from/${sourceRef}`, "POST", undefined, actor),
};

// ---- Supply-Chain Finance (SCF) product paper (anchor programme + spokes) ----
export const scf = {
  list: (anchorRef?: string) =>
    call<any[]>(`/origination/api/scf/programs${anchorRef ? `?anchorRef=${encodeURIComponent(anchorRef)}` : ""}`, "GET"),
  get: (scfRef: string) => call<any>(`/origination/api/scf/programs/${scfRef}`, "GET"),
  create: (body: any, actor: string) => call<any>("/origination/api/scf/programs", "POST", body, actor),
  addSpoke: (scfRef: string, body: any, actor: string) =>
    call<any>(`/origination/api/scf/programs/${scfRef}/spokes`, "POST", body, actor),
  submit: (scfRef: string, actor: string) =>
    call<any>(`/origination/api/scf/programs/${scfRef}/submit`, "POST", undefined, actor),
  approve: (scfRef: string, body: any, actor: string) =>
    call<any>(`/origination/api/scf/programs/${scfRef}/approve`, "POST", body, actor),
  reject: (scfRef: string, body: any, actor: string) =>
    call<any>(`/origination/api/scf/programs/${scfRef}/reject`, "POST", body, actor),
  withdraw: (scfRef: string, actor: string) =>
    call<any>(`/origination/api/scf/programs/${scfRef}/withdraw`, "POST", undefined, actor),
};

// ---- document generation (templates · clause surgery · confirm) ----
export const docs = {
  templates: () => call<any[]>("/decision/api/docs/templates", "GET"),
  tncClauses: () => call<any[]>("/decision/api/docs/tnc-clauses", "GET"),
  generate: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/docs/applications/${ref}/generate`, "POST", body, actor),
  list: (ref: string) => call<any[]>(`/decision/api/docs/applications/${ref}`, "GET"),
  get: (id: number) => call<any>(`/decision/api/docs/${id}`, "GET"),
  addClause: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/docs/${id}/clauses`, "POST", body, actor),
  removeClause: (id: number, clauseRef: string, actor: string) =>
    call<any>(`/decision/api/docs/${id}/clauses/${encodeURIComponent(clauseRef)}`, "DELETE", undefined, actor),
  editClause: (id: number, clauseRef: string, body: any, actor: string) =>
    call<any>(`/decision/api/docs/${id}/clauses/${encodeURIComponent(clauseRef)}/edit`, "POST", body, actor),
  confirm: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/docs/${id}/confirm`, "POST", body, actor),
  // A confirm-locked document needs a reason (>= 10 chars) and a third named human —
  // neither its generator nor its confirmer may unwind the sign-off. A DRAFT needs neither.
  withdraw: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/docs/${id}/withdraw`, "POST", body, actor),
};

// ---- AI narrative commentary ----
export const commentary = {
  draft: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/commentary/applications/${ref}/draft`, "POST", body, actor),
  list: (ref: string, section?: string) =>
    call<any[]>(`/decision/api/commentary/applications/${ref}${section ? `?section=${section}` : ""}`, "GET"),
  review: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/commentary/${id}/review`, "POST", body, actor),
  edit: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/commentary/${id}/edit`, "POST", body, actor),
};

// ---- pricing optimiser (goal-seek) + concession-exception approval ----
export const optimiser = {
  optimise: (ref: string, body: any, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/pricing/optimise`, "POST", body, actor),
  proposeException: (ref: string, body: any, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/pricing/exception`, "POST", body, actor),
  listExceptions: (ref: string) => call<any[]>(`/risk/api/risk/${ref}/pricing/exception`, "GET"),
  pendingExceptions: () => call<any[]>("/risk/api/risk/pricing/exception/pending", "GET"),
  decideException: (id: number, body: any, actor: string) =>
    call<any>(`/risk/api/risk/pricing/exception/${id}/decision`, "POST", body, actor),
};

// ---- Theme T: the Sharia board's review of an Islamic deal (decision-service /api/sharia) ----
/** The one verdict routing also reads; the screen renders it and never re-derives the rule. */
export type ShariaOpinion = {
  voter: string; outcome: "APPROVE" | "REJECT" | string; rationale?: string | null; conditions?: string[]; castAt?: string | null;
};
export type ShariaVerdict = {
  applicationReference: string; stageKey: string;
  status: "NOT_APPLICABLE" | "NOT_CONVENED" | "IN_REVIEW" | "APPROVED" | "REJECTED" | "STALE" | string;
  refusal?: string | null; reason?: string | null; contract?: string | null; nature?: string | null;
  facilityTypes?: string[]; roundNo?: number | null; quorum?: number | null; convenedBy?: string | null;
  convenedAt?: string | null; pricingId?: number | null; pricingAcceptedBy?: string | null;
  currentPricingId?: number | null; currentAcceptedBy?: string | null; structureFingerprint?: string | null;
  currentStructureFingerprint?: string | null; opinions?: ShariaOpinion[]; approvals?: number; dissents?: number;
  islamicWindowNote?: string | null; rmOfRecord?: string | null; rmOfRecordReason?: string | null;
  /**
   * Votes on this round's entry that do not count: ENGINE_ONLY (recorded on the workflow gate with no opinion through
   * decision-service) or OTHER_PINS (an approval given on an earlier round, on another price of record or facilities).
   */
  uncountedEngineVotes?: Array<{
    voter: string; outcome: string; castAt?: string | null; reason?: string | null;
    basis?: "ENGINE_ONLY" | "OTHER_PINS" | string; givenInRound?: number | null;
  }>;
  /** A dissent recorded through decision-service that the workflow holds on another entry of the stage: it stands. */
  standingDissents?: Array<{
    voter: string; outcome?: string; rationale?: string | null; castAt?: string | null; entryStamp?: number | null;
  }>;
  /** A round the workflow voided (a send-back to or before the stage): stated, never counted; the board convenes again. */
  voidedRound?: {
    roundNo?: number | null; convenedBy?: string | null; opinions?: ShariaOpinion[]; liveStageStatus?: string | null;
    /** The workflow's last convener of the stage's gate; on a re-entered stage only `reconveneOnlyBy` may convene. */
    engineConvener?: string | null; reconveneOnlyBy?: string | null;
    /** The stage is COMPLETE / SKIPPED on its current entry: the workflow opens no new round there. */
    stageClosed?: boolean;
    /** Approvals the workflow holds on the stage's current entry, given on an earlier round (counted only on the same pins). */
    heldOnEntry?: Array<{
      voter: string; outcome?: string; castAt?: string | null; givenInRound?: number | null; samePins?: boolean;
      reason?: string | null;
    }>;
  } | null;
  roundVoided?: boolean; engineStageStatus?: string | null;
  /** Whether the deal's lifecycle carries the declared Sharia board stage (null: it could not be read). */
  stageInFlow?: boolean | null; stageInFlowReason?: string | null;
  /** NOT_STATED when the price of record could not be read (with the reason); never read as "moved". */
  currentPricing?: string | null; currentPricingReason?: string | null;
  /** T3: present only once a decision-local round (AMENDMENT / REREVIEW) exists. */
  standingRound?: { roundNo?: number; kind?: "LIFECYCLE" | "AMENDMENT" | "REREVIEW" | string; amendmentId?: number } | null;
  localRounds?: ShariaLocalRound[];
  reviewPolicy?: { rereviewScholarsMustDiffer?: boolean | null; basis?: "MASTER" | "BUILT_IN_DEFAULT" | "NOT_STATED" | string;
    reason?: string | null; recordKey?: string | null; illustrative?: boolean } | null;
};
/** T3: a decision-local Sharia round, voted in decision-service (never on the workflow engine). */
export type ShariaLocalRound = {
  roundNo: number; kind: "AMENDMENT" | "REREVIEW" | string; amendmentId?: number | null; amendmentStatus?: string | null;
  facilityRef?: string | null; amendmentProposedBy?: string | null; quorum: number; convenedBy?: string | null;
  convenedAt?: string | null; pricingId?: number | null; opinions?: Array<{ voter: string; outcome: string;
    rationale?: string | null; conditions?: string[]; castAt?: string | null }>;
  approvals?: number; dissents?: number; status: string; refusal?: string | null; reason?: string | null;
  moved?: string[]; open?: boolean; closedByVotes?: boolean;
  /** The round standing before this one and its scholars (rereviewScholarsMustDiffer keeps them out of this round). */
  standingRoundBefore?: number | null; standingRoundScholars?: string[];
};
/** T3: an amendment's own Sharia verdict (its latest round). */
export type ShariaAmendmentVerdict = {
  applicationReference: string; amendmentId: number; facilityRef?: string | null; facilityType?: string | null;
  amendmentStatus?: string | null; proposedBy?: string | null; contract?: string | null; status: string;
  refusal?: string | null; reason?: string | null; roundNo?: number | null; quorum?: number | null;
  convenedBy?: string | null; approvals?: number; dissents?: number; rounds?: ShariaLocalRound[];
  rmOfRecord?: string | null; rmOfRecordReason?: string | null;
  reviewPolicy?: ShariaVerdict["reviewPolicy"]; dealStatus?: string | null; dealRefusal?: string | null;
  dealReason?: string | null; liveMurabahaTrade?: string | null;
};
export const sharia = {
  verdict: (ref: string) => call<ShariaVerdict>(`/decision/api/sharia/${encodeURIComponent(ref)}`, "GET"),
  convene: (ref: string, note: string, actor: string) =>
    call<any>(`/decision/api/sharia/${encodeURIComponent(ref)}/convene`, "POST", { note }, actor),
  opinion: (ref: string, body: { outcome: "APPROVE" | "REJECT"; rationale: string; conditions: string[]; roundNo?: number },
    actor: string) =>
    call<any>(`/decision/api/sharia/${encodeURIComponent(ref)}/opinions`, "POST", body, actor),
  // T3 — decision-local rounds after the credit decision
  amendmentVerdict: (ref: string, amendmentId: number) =>
    call<ShariaAmendmentVerdict>(`/decision/api/sharia/${encodeURIComponent(ref)}/amendments/${amendmentId}`, "GET"),
  conveneAmendment: (ref: string, amendmentId: number, note: string, actor: string) =>
    call<any>(`/decision/api/sharia/${encodeURIComponent(ref)}/amendments/${amendmentId}/convene`, "POST", { note }, actor),
  rereview: (ref: string, note: string, actor: string) =>
    call<any>(`/decision/api/sharia/${encodeURIComponent(ref)}/rereview`, "POST", { note }, actor),
};

/** Theme T2 — the commodity Murabaha sequence (decision-service): purchase, broker confirmations, sale to the customer. */
export type CommodityPrecondition = { key: string; source: string; met: boolean | null; status?: string; reason?: string };
export type CommodityStep = {
  stepId: number; step: string; actor?: string; actorType?: string; recordedAt?: string; brokerStatedAt?: string | null;
  commodity?: string | null; quantity?: string | null; unit?: string | null; price?: string | null; currency?: string | null;
  certificateRef?: string | null; owner?: string | null; evidenceDocumentId?: number | null; evidenceSha256?: string | null;
  ingestionKey?: string | null; detail?: string | null; note?: string | null;
};
export type CommodityTradeView = {
  tradeId: number; applicationReference: string; facilityRef: string; tradeNo: number; brokerCode: string;
  brokerOrderRef?: string | null; clientOrderId: string; commodity: string; amount?: string | null; currency?: string | null;
  status: string; createdBy?: string; createdAt?: string; steps: CommodityStep[];
};
export type CommodityFacilityView = {
  facilityRef: string; facilityType: string; contract: string; amount?: number | null; currency?: string | null;
  trades: CommodityTradeView[]; preconditions: CommodityPrecondition[];
  nextStep: { step: string; reason: string; tradeId?: number };
};
export type CommodityBrokerView = {
  code: string; name: string; commodities: string[]; currencies: string[]; jurisdictions: string[]; egressAllowed: boolean;
};
export type CommodityMurabahaView = {
  applicationReference: string; deterministic: boolean; status: "APPLICABLE" | "NOT_APPLICABLE"; reason?: string;
  rmOfRecord?: string | null; rmOfRecordReason?: string; brokers?: CommodityBrokerView[] | null; brokersReason?: string;
  facilities: CommodityFacilityView[];
};
export const commodity = {
  view: (ref: string) => call<CommodityMurabahaView>(`/decision/api/commodity-murabaha/${encodeURIComponent(ref)}`, "GET"),
  purchase: (ref: string, facilityRef: string, body: { brokerCode: string; commodity: string; note?: string }, actor: string) =>
    call<any>(`/decision/api/commodity-murabaha/${encodeURIComponent(ref)}/facilities/${encodeURIComponent(facilityRef)}/purchase`,
      "POST", body, actor),
  resend: (tradeId: number, actor: string) =>
    call<any>(`/decision/api/commodity-murabaha/trades/${tradeId}/resend`, "POST", {}, actor),
  fetchConfirmations: (tradeId: number, actor: string) =>
    call<any>(`/decision/api/commodity-murabaha/trades/${tradeId}/confirmations/fetch`, "POST", {}, actor),
  sale: (tradeId: number, body: { acceptanceDocumentId: number; note?: string }, actor: string) =>
    call<any>(`/decision/api/commodity-murabaha/trades/${tradeId}/sale`, "POST", body, actor),
  cancel: (tradeId: number, reason: string, actor: string) =>
    call<any>(`/decision/api/commodity-murabaha/trades/${tradeId}/cancel`, "POST", { reason }, actor),
};

// ---- downstream export feeds (ERM · Finance/GL · CPR) ----
export const exports = {
  erm: (actor: string) => call<any>("/portfolio/api/exports/erm", "POST", undefined, actor),
  financeGl: (actor: string) => call<any>("/portfolio/api/exports/finance-gl", "POST", undefined, actor),
  cpr: (actor: string) => call<any>("/portfolio/api/exports/cpr", "POST", undefined, actor),
  crilc: (actor: string) => call<any>("/portfolio/api/exports/crilc", "POST", undefined, actor),
  batches: (destination?: string) =>
    call<any[]>("/portfolio/api/exports/batches" + (destination ? `?destination=${destination}` : ""), "GET"),
  batch: (id: number) => call<any>(`/portfolio/api/exports/batches/${id}`, "GET"),
};

// ---- GenAI document intelligence ----
export const docIntel = {
  extract: (docId: number, actor: string) => call<any>(`/origination/api/doc-intel/documents/${docId}/extract`, "POST", undefined, actor),
  extractions: (docId: number) => call<any[]>(`/origination/api/doc-intel/documents/${docId}/extractions`, "GET"),
  confirm: (id: number, body: any, actor: string) => call<any>(`/origination/api/doc-intel/extractions/${id}/confirm`, "POST", body, actor),
  reject: (id: number, body: any, actor: string) => call<any>(`/origination/api/doc-intel/extractions/${id}/reject`, "POST", body, actor),
  normalise: (body: any, actor: string) => call<any>("/origination/api/doc-intel/normalise-language", "POST", body, actor),
  translate: (body: any, actor: string) => call<any>("/origination/api/doc-intel/translate", "POST", body, actor),
  checks: (docId: number) => call<any>(`/origination/api/doc-intel/documents/${docId}/checks`, "GET"),
  // E3 — cross-lingual document AI: pages with layout + language, side-by-side translations and their human gate
  pages: (docId: number) => call<any>(`/origination/api/doc-intel/documents/${docId}/pages`, "GET"),
  translateDocument: (docId: number, body: { targetLanguage: string; pages?: number[] }, actor: string) =>
    call<any>(`/origination/api/doc-intel/documents/${docId}/translations`, "POST", body, actor),
  translations: (docId: number) => call<any[]>(`/origination/api/doc-intel/documents/${docId}/translations`, "GET"),
  verifyTranslation: (id: number, note: string, actor: string) =>
    call<any>(`/origination/api/doc-intel/translations/${id}/verify`, "POST", { note }, actor),
  rejectTranslation: (id: number, note: string, actor: string) =>
    call<any>(`/origination/api/doc-intel/translations/${id}/reject`, "POST", { note }, actor),
  languages: (target = "en") => call<any>(`/origination/api/doc-intel/languages?target=${encodeURIComponent(target)}`, "GET"),
};

/** E3 — questions across one deal's documents, cited to document / page / block or abstained (decision-service). */
export const dealDocuments = {
  ask: (ref: string, question: string, actor: string) =>
    call<any>(`/decision/api/deal-documents/${encodeURIComponent(ref)}/ask`, "POST", { question }, actor),
  answers: (ref: string) => call<any[]>(`/decision/api/deal-documents/${encodeURIComponent(ref)}/answers`, "GET"),
};

/** G3 — the data-protection hub (counterparty-service /api/privacy) over every service's /api/data-protection. */
export const privacy = {
  overview: () => call<any>("/counterparty/api/privacy/overview", "GET"),
  masking: (actor: string) => call<any>(`/counterparty/api/privacy/masking?actor=${encodeURIComponent(actor)}`, "GET"),
  consents: (subjectRef?: string) =>
    call<any[]>(`/counterparty/api/privacy/consents${subjectRef ? `?subjectRef=${encodeURIComponent(subjectRef)}` : ""}`, "GET"),
  sweeps: () => call<any[]>("/counterparty/api/privacy/sweeps", "GET"),
  requestSweep: (body: { asOf?: string; note?: string; subjectRef?: string }, actor: string) =>
    call<any>("/counterparty/api/privacy/sweeps", "POST", body, actor),
  approveSweep: (id: number, note: string, actor: string) =>
    call<any>(`/counterparty/api/privacy/sweeps/${id}/approve`, "POST", { note }, actor),
  rejectSweep: (id: number, note: string, actor: string) =>
    call<any>(`/counterparty/api/privacy/sweeps/${id}/reject`, "POST", { note }, actor),
  requests: () => call<any[]>("/counterparty/api/privacy/requests", "GET"),
  register: (body: any, actor: string) => call<any>("/counterparty/api/privacy/requests", "POST", body, actor),
  assign: (id: number, handler: string, actor: string) =>
    call<any>(`/counterparty/api/privacy/requests/${id}/assign`, "POST", { handler }, actor),
  exportData: (id: number, actor: string) => call<any>(`/counterparty/api/privacy/requests/${id}/export`, "GET", undefined, actor),
  erasureAssessment: (id: number) => call<any>(`/counterparty/api/privacy/requests/${id}/erasure-assessment`, "GET"),
  proposeErasure: (id: number, actor: string) =>
    call<any>(`/counterparty/api/privacy/requests/${id}/erasure`, "POST", undefined, actor),
  approveErasure: (id: number, note: string, actor: string) =>
    call<any>(`/counterparty/api/privacy/requests/${id}/erasure/approve`, "POST", { note }, actor),
  complete: (id: number, outcome: string, note: string, actor: string) =>
    call<any>(`/counterparty/api/privacy/requests/${id}/complete`, "POST", { outcome, note }, actor),
};

// ---- decision ----
/**
 * GET /api/decisions/doa/ladder — the active DOA_MATRIX as decision-service routes on it. `matrixCurrency` /
 * `matrixCurrencySource` are the currency the tiers are compared in, resolved by routing's own
 * DoaExposure.matrixCurrency (PACK · JURISDICTION_DEFAULT · FX_BASE; UNRESOLVED with `matrixCurrencyProblem` when
 * the FX base cannot be read). Other pack fields pass through as the pack states them.
 */
export type DoaLadder = {
  jurisdiction: string; pack: string | null; tiers: Record<string, any>[]; committeeLadder: Record<string, any>[];
  escalationMatrix: Record<string, any>[]; linesOfDefence: Record<string, any>; hurdleGrade?: string | null;
  deviationEscalatesOneLevel: boolean; belowHurdleRequiresEscalation: boolean;
  matrixCurrency: string | null;
  matrixCurrencySource: "PACK" | "JURISDICTION_DEFAULT" | "FX_BASE" | "UNRESOLVED";
  matrixCurrencyProblem?: string;
};

/**
 * One exposure norm as limit-service evaluates it (B4, POST /limits/api/limits/norms/evaluate). Every figure is in the
 * evaluation's own `currency`; a NOT_APPLICABLE / NOT_EVALUATED norm carries no figures, only its `reason`.
 */
export type ExposureNormRow = {
  norm: string; status: "WITHIN" | "BREACH" | "NOT_APPLICABLE" | "NOT_EVALUATED" | string;
  key?: string | number | null; limit?: number | null; limitRule?: string | null;
  existingExposure?: number | null; pipelineExposure?: number | null; dealExposure?: number | null;
  exposureAfter?: number | null; headroom?: number | null; breached: boolean;
  breachAuthority?: string | null; breachAuthoritySource?: string | null; scope?: string | null; reason?: string | null;
};
/** limit-service's evaluation, quoted verbatim by decision-service. */
export type ExposureNormEvaluation = {
  source?: string; deterministic?: boolean; currency?: string | null; currencySource?: string | null;
  basis?: string | null; fx?: { snapshotVersion?: number | null } | null;
  pack?: { type?: string; code?: string; version?: number } | null;
  norms: ExposureNormRow[]; breached: string[]; withinNorms: boolean; notEvaluated?: string[]; summary?: string;
};
/** What a breach did to the routing (decision-service's ExposureNormEscalation). */
export type ExposureNormEscalation = {
  breached: string[]; requiredByNorms?: string | null; baseAuthority?: string | null;
  requiredAuthority?: string | null; lifted?: boolean | null; note?: string | null;
};
/** routingBasis.exposureNorms (recorded) or the preview's exposureNorms. */
export type ExposureNormsSection = {
  source?: string; evaluation?: ExposureNormEvaluation; escalation?: ExposureNormEscalation;
  collateralCurrencyBasis?: string | null;
};
/** GET /decision/api/decisions/{ref}/exposure-norms — read-only; nothing is recorded. */
export type ExposureNormsPreview = {
  applicationReference: string; preview: true; note?: string; exposureNorms: ExposureNormsSection;
  requiredAuthority?: string | null; committeeMode?: boolean | null; quorumRequired?: number | null;
};

export const decision = {
  route: (ref: string, actor: string) => call<any>(`/decision/api/decisions/${ref}/route`, "POST", undefined, actor),
  /** Read-only preview of the exposure norms a route would evaluate now (B4). */
  exposureNorms: (ref: string) => call<ExposureNormsPreview>(`/decision/api/decisions/${ref}/exposure-norms`, "GET"),
  decide: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/decisions/${ref}/decide`, "POST", body, actor),
  latest: (ref: string) => call<any>(`/decision/api/decisions/${ref}`, "GET"),
  /** H.3 automated decision lane: evaluations + shadow rows (DETERMINISTIC, policy-pinned). */
  autoDecisions: (ref: string) => call<any>(`/decision/api/decisions/${ref}/auto-decisions`, "GET"),
  committeeNote: (ref: string) => call<any>(`/decision/api/decisions/${ref}/committee-note`, "GET"),
  covenants: (ref: string) => call<any[]>(`/decision/api/decisions/${ref}/covenants`, "GET"),
  addCovenant: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/decisions/${ref}/covenants`, "POST", body, actor),
  suggest: (grade: string) => call<any[]>(`/decision/api/decisions/${grade}/covenants/suggest?grade=${grade}`, "GET"),
  testCovenants: (ref: string, actor: string) =>
    call<any[]>(`/decision/api/decisions/${ref}/covenants/test`, "POST", undefined, actor),
  covenantTests: (ref: string) => call<any[]>(`/decision/api/decisions/${ref}/covenants/tests`, "GET"),
  // covenant intelligence (advisory extraction + certificate assessment)
  covExtract: (ref: string, text: string, actor: string) =>
    call<any[]>(`/decision/api/covenants/intel/${ref}/extract`, "POST", { text }, actor),
  covExtractions: (ref: string) => call<any[]>(`/decision/api/covenants/intel/${ref}/extractions`, "GET"),
  covConfirmExtraction: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/intel/extractions/${id}/confirm`, "POST", body, actor),
  covRejectExtraction: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/intel/extractions/${id}/reject`, "POST", body, actor),
  certAssess: (ref: string, text: string, actor: string) =>
    call<any[]>(`/decision/api/covenants/intel/${ref}/certificate/assess`, "POST", { text }, actor),
  certAssessments: (ref: string) =>
    call<any[]>(`/decision/api/covenants/intel/${ref}/certificate/assessments`, "GET"),
  certConfirm: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/intel/certificate/assessments/${id}/confirm`, "POST", body, actor),
  certReject: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/intel/certificate/assessments/${id}/reject`, "POST", body, actor),
  // Credit proposal: optional CAM `format` (omitted -> deal-segment default -> STANDARD, byte-identical
  // to the pre-format proposal). Existing callers pass no format and keep working unchanged.
  generateProposal: (ref: string, actor: string, format?: string) =>
    call<any>(`/decision/api/decisions/${ref}/credit-proposal/generate`, "POST",
      format ? { format } : undefined, actor),
  latestProposal: (ref: string) => call<any>(`/decision/api/decisions/${ref}/credit-proposal`, "GET"),
  proposalVersions: (ref: string) => call<any[]>(`/decision/api/decisions/${ref}/credit-proposal/versions`, "GET"),
  // A named person signs off the credit proposal of record — its latest version (D-L2 (d)); never its generator.
  signOffProposal: (ref: string, version: number | undefined, actor: string) =>
    call<any>(`/decision/api/decisions/${ref}/credit-proposal/sign-off`, "POST",
      version != null ? { version } : undefined, actor),
  // committee / quorum voting (D9/committee mode) + sanction letter (P1 decisioning loop)
  votes: (ref: string) => call<any[]>(`/decision/api/decisions/${ref}/votes`, "GET"),
  sanctionLetter: (ref: string, actor: string) =>
    call<any>(`/decision/api/decisions/${ref}/sanction-letter`, "POST", undefined, actor),
  // Available CAM proposal formats for the picker; optional segment flags/sorts the default first.
  proposalFormats: (segment?: string) =>
    call<any[]>(`/decision/api/decisions/proposal-formats${segment ? `?segment=${encodeURIComponent(segment)}` : ""}`, "GET"),
  // Render-only, NON-persisting proposal under a chosen CAM format (side-by-side compare). Reuses
  // the format-aware assembly of `generate` but writes NO version and stamps NO audit — comparing
  // formats never spams versions. `generate` stays the real, persisting action.
  previewProposal: (ref: string, format?: string) =>
    call<{
      applicationReference: string; format: string; label: string; sections: string[];
      markdown: string; html: string; citations: Record<string, any>; llmDrafted: boolean;
    }>(`/decision/api/decisions/${ref}/credit-proposal/preview${format ? `?format=${encodeURIComponent(format)}` : ""}`, "GET"),
  // ---- [UI foundation] decision history + DoA ladder ----
  history: (ref: string) => call<any[]>(`/decision/api/decisions/${ref}/history`, "GET"),
  /** The DoA ladder for a jurisdiction (server default IN-RBI when omitted), with the currency its tiers are in. */
  doaLadder: (jurisdiction?: string) =>
    call<DoaLadder>(`/decision/api/decisions/doa/ladder${jurisdiction ? `?jurisdiction=${encodeURIComponent(jurisdiction)}` : ""}`, "GET"),
};

// ---- conflict-of-interest (COI) attestations ----
export const coi = {
  list: (subjectRef: string) =>
    call<any[]>(`/decision/api/coi?subjectRef=${encodeURIComponent(subjectRef)}`, "GET"),
  get: (coiRef: string) => call<any>(`/decision/api/coi/${coiRef}`, "GET"),
  attest: (
    body: { subjectType: string; subjectRef: string; role?: string; declaration: string; note?: string },
    actor: string,
  ) => call<any>("/decision/api/coi", "POST", body, actor),
};

// ---- committee meetings (U2 f): agenda, attendance against quorum, session, deterministic minutes ----
const cm = (id: number) => `/decision/api/committee-meetings/${id}`;
export const committeeMeetings = {
  list: (label?: string, status?: string) => {
    const q = new URLSearchParams();
    if (label) q.set("label", label);
    if (status) q.set("status", status);
    const qs = q.toString();
    return call<any[]>(`/decision/api/committee-meetings${qs ? `?${qs}` : ""}`, "GET");
  },
  get: (id: number) => call<any>(cm(id), "GET"),
  open: (body: { committeeLabel: string; meetingDate: string; title?: string; chair: string }, actor: string) =>
    call<any>("/decision/api/committee-meetings", "POST", body, actor),
  cancel: (id: number, reason: string, actor: string) => call<any>(`${cm(id)}/cancel`, "POST", { reason }, actor),
  buildAgenda: (id: number, references: string[] | undefined, actor: string) =>
    call<any>(`${cm(id)}/agenda/build`, "POST", references && references.length ? { references } : {}, actor),
  removeItem: (id: number, itemId: number, reason: string, actor: string) =>
    call<any>(`${cm(id)}/agenda/${itemId}/remove`, "POST", { reason }, actor),
  attendance: (id: number, body: { attendee: string; capacity?: string; status: string }, actor: string) =>
    call<any>(`${cm(id)}/attendance`, "PUT", body, actor),
  start: (id: number, actor: string) => call<any>(`${cm(id)}/start`, "POST", {}, actor),
  end: (id: number, actor: string) => call<any>(`${cm(id)}/end`, "POST", {}, actor),
  draftMinutes: (id: number, actor: string) => call<any>(`${cm(id)}/minutes/draft`, "POST", {}, actor),
  confirmMinutes: (id: number, version: number, actor: string) =>
    call<any>(`${cm(id)}/minutes/${version}/confirm`, "POST", {}, actor),
  minutesPrintHtml: (id: number, version: number, actor: string) => fetchText(`${cm(id)}/minutes/${version}/print`, actor),
};

// ---- CAM annexures (master-driven authoring artifacts attached to a deal/proposal) ----
export const annexures = {
  list: (q?: { subjectRef?: string; status?: string; type?: string }) => {
    const p = new URLSearchParams();
    if (q?.subjectRef) p.set("subjectRef", q.subjectRef);
    if (q?.status) p.set("status", q.status);
    if (q?.type) p.set("type", q.type);
    const qs = p.toString();
    return call<any[]>("/decision/api/annexures" + (qs ? `?${qs}` : ""), "GET");
  },
  get: (ref: string) => call<any>(`/decision/api/annexures/${ref}`, "GET"),
  create: (body: any, actor: string) => call<any>("/decision/api/annexures", "POST", body, actor),
  updateSections: (ref: string, body: { sections?: any; aiDraft?: boolean; hint?: string }, actor: string) =>
    call<any>(`/decision/api/annexures/${ref}/sections`, "PUT", body, actor),
  submit: (ref: string, actor: string) =>
    call<any>(`/decision/api/annexures/${ref}/submit`, "POST", undefined, actor),
  review: (ref: string, notes: string, actor: string) =>
    call<any>(`/decision/api/annexures/${ref}/review`, "POST", { notes }, actor),
  approve: (ref: string, notes: string, actor: string) =>
    call<any>(`/decision/api/annexures/${ref}/approve`, "POST", { notes }, actor),
  reject: (ref: string, reason: string, actor: string) =>
    call<any>(`/decision/api/annexures/${ref}/reject`, "POST", { reason }, actor),
};
// ---- document comparison / incremental-change diff (CLoM F57) ----
// Deterministic, read-only structured comparison of two versioned artifacts already in
// decision-service: two credit-proposal versions (leftRef/rightRef = version numbers) or two
// generated-document versions (leftRef/rightRef = document ids). Returns a change table
// (ADDED/REMOVED/CHANGED/UNCHANGED). Never mutates either source.
export type DiffRow = {
  section: string; changeType: "ADDED" | "REMOVED" | "CHANGED" | "UNCHANGED";
  oldValue: string | null; newValue: string | null;
};
export type Comparison = {
  comparisonRef: string; kind: string; subjectRef: string;
  leftRef: string; rightRef: string; leftLabel: string; rightLabel: string;
  added: number; removed: number; changed: number; unchanged: number;
  advisory: boolean; createdBy: string; createdAt: string; diff: DiffRow[];
};
export const docCompare = {
  list: (subjectRef: string) =>
    call<Comparison[]>(`/decision/api/doc-compare?subjectRef=${encodeURIComponent(subjectRef)}`, "GET"),
  get: (comparisonRef: string) => call<Comparison>(`/decision/api/doc-compare/${comparisonRef}`, "GET"),
  compare: (
    body: { kind: string; subjectRef: string; leftRef: string; rightRef: string },
    actor: string,
  ) => call<Comparison>("/decision/api/doc-compare", "POST", body, actor),
};

// ---- notings (governed decision records: TOD, CAM note, product paper, deferrals, …) ----
export const notings = {
  list: (params?: { subjectRef?: string; status?: string; type?: string }) => {
    const q = new URLSearchParams();
    if (params?.subjectRef) q.set("subjectRef", params.subjectRef);
    if (params?.status) q.set("status", params.status);
    if (params?.type) q.set("type", params.type);
    const qs = q.toString();
    return call<any[]>(`/decision/api/notings${qs ? `?${qs}` : ""}`, "GET");
  },
  get: (ref: string) => call<any>(`/decision/api/notings/${ref}`, "GET"),
  create: (body: any, actor: string) => call<any>("/decision/api/notings", "POST", body, actor),
  submit: (ref: string, actor: string) =>
    call<any>(`/decision/api/notings/${ref}/submit`, "POST", undefined, actor),
  approve: (ref: string, note: string | undefined, actor: string) =>
    call<any>(`/decision/api/notings/${ref}/approve`, "POST", { note }, actor),
  cadAuthorize: (ref: string, note: string | undefined, actor: string) =>
    call<any>(`/decision/api/notings/${ref}/cad-authorize`, "POST", { note }, actor),
  reject: (ref: string, reason: string, actor: string) =>
    call<any>(`/decision/api/notings/${ref}/reject`, "POST", { reason }, actor),
  reverse: (ref: string, reason: string, actor: string) =>
    call<any>(`/decision/api/notings/${ref}/reverse`, "POST", { reason }, actor),
  withdraw: (ref: string, actor: string) =>
    call<any>(`/decision/api/notings/${ref}/withdraw`, "POST", undefined, actor),
};

// ---- portfolio book currency (portfolio-service BookMoney / BookConversion) ----
// Every book aggregate states the ONE currency its single figures are in and how it got there:
//   SINGLE_CURRENCY — every exposure is in that currency (no FX read; fxSnapshot null)
//   FX_CONVERTED    — each currency converted into it at limit-service's governed FX (fxSnapshot = evidence)
//   FX_UNAVAILABLE  — some currency has no governed rate: the book's single figures are NULL (not stated),
//                     a limit view's figures cover the convertible exposures only and the rest are excluded
// A response from a service that predates this names no basis at all (every field below is optional, so a
// legacy response still type-checks and renders as "currency basis not stated by the service").
export type BookCurrencyBasis = "SINGLE_CURRENCY" | "FX_CONVERTED" | "FX_UNAVAILABLE" | string;
/** The FX evidence of a converted aggregate: the governed table, its snapshot and the rates used / missing. */
export type BookFxEvidence = {
  source?: string | null; available?: boolean | null; base?: string | null;
  asOf?: string | null; snapshotVersion?: number | string | null; into?: string | null;
  ratesUsed?: Record<string, number> | null; missingRates?: string[] | null; unavailableReason?: string | null;
};
/** The currency truth fields every book aggregate carries (totals responses). */
export type BookTotalsTruth = {
  reportingCurrency?: string | null; totalsCurrency?: string | null; basis?: BookCurrencyBasis | null;
  fxSnapshot?: BookFxEvidence | null; warnings?: string[] | null;
};
/** amount per currency, unconverted (a bucket with no stated currency is keyed "UNSTATED"). */
export type ByCurrency = Record<string, number>;
export type PortfolioSummary = BookTotalsTruth & {
  exposureCount: number;
  totalEad: number | null; totalRwa: number | null; totalReportedProvision: number | null;
  byStage: Record<string, number>; provisionByStage: Record<string, number | null>; openSignals: number;
  exposureCountByCurrency?: Record<string, number>; eadByCurrency?: ByCurrency; rwaByCurrency?: ByCurrency;
  provisionByCurrency?: ByCurrency; provisionByStageCurrency?: Record<string, ByCurrency>;
};
export type StressOutcome = {
  scenario: string; baselineEcl: number | null; stressedEcl: number | null;
  eclIncrease: number | null; stressedRwa: number | null;
};
export type StressResult = BookTotalsTruth & {
  outcomes: StressOutcome[]; outcomesByCurrency?: Record<string, StressOutcome[]>;
};
/** Composition (also the `composition` block of /mis/dashboard): bucket figures in totalsCurrency, or null. */
export type BookComposition = BookTotalsTruth & {
  exposureCount: number; totalEad: number | null;
  bySegment: Record<string, number | null>; byGrade: Record<string, number | null>;
  byJurisdiction: Record<string, number | null>; byStatus: Record<string, number | null>;
  exposureCountByCurrency?: Record<string, number>; eadByCurrency?: ByCurrency;
  bySegmentCurrency?: Record<string, ByCurrency>; byGradeCurrency?: Record<string, ByCurrency>;
  byJurisdictionCurrency?: Record<string, ByCurrency>; byStatusCurrency?: Record<string, ByCurrency>;
};
export type Portfolio360 = BookTotalsTruth & {
  exposureCount: number; totalEad: number | null; totalRwa: number | null; openSignals: number;
  byInternalRating: Record<string, number | null>; bySegment: Record<string, number | null>;
  byJurisdiction: Record<string, number | null>; byStatus: Record<string, number>;
  byVintageYear: Record<string, number | null>;
  exposureCountByCurrency?: Record<string, number>; eadByCurrency?: ByCurrency; rwaByCurrency?: ByCurrency;
  byInternalRatingCurrency?: Record<string, ByCurrency>; bySegmentCurrency?: Record<string, ByCurrency>;
  byJurisdictionCurrency?: Record<string, ByCurrency>; byVintageYearCurrency?: Record<string, ByCurrency>;
};
export type EclByStage = BookTotalsTruth & {
  byJurisdictionStage: Record<string, Record<string, number | null>>;
  byJurisdictionStageCurrency?: Record<string, Record<string, ByCurrency>>;
};
/**
 * A limit view (name / sector / segment concentration, the multi-dimensional view, the correlation stress):
 * every amount is in `currency` (the jurisdiction's: PACK / JURISDICTION_DEFAULT / FX_BASE), each EAD converted
 * before aggregating. Under FX_UNAVAILABLE the figures still stand, over `coveredExposureCount` exposures; the
 * rest are listed in `excludedExposures`. NB a dimension's own `basis` (CAPITAL / PORTFOLIO) is its LIMIT basis.
 */
export type BookLimitTruth = {
  currency?: string | null; currencySource?: string | null; basis?: BookCurrencyBasis | null;
  exposureByCurrency?: ByCurrency | null; coveredExposureCount?: number | null;
  excludedExposureCount?: number | null; excludedExposures?: string[] | null;
  fxSnapshot?: BookFxEvidence | null; warnings?: string[] | null;
};
export type ConcentrationLine = {
  key: string; label?: string | null; exposure: number; share: number; limitAmount?: number;
  utilisation: number; breach?: boolean; band?: string | null;
};
export type ConcentrationView = BookLimitTruth & {
  jurisdiction: string; totalExposure: number; capitalBase: number;
  singleName: ConcentrationLine[]; sector: ConcentrationLine[]; segment: ConcentrationLine[]; breaches: string[];
};
export type MultiDimConcentrationView = BookLimitTruth & {
  jurisdiction: string; totalExposure: number; capitalBase: number; dimensionCount: number; totalBreaches: number;
  dimensions: any[]; breaches: string[];
};
export type ConcentrationStressResult = BookLimitTruth & {
  shockedSector?: string; baseExpectedLoss: number; stressedExpectedLoss: number; incrementalLoss: number;
  stressedLossPctOfCapital: number; capitalBreach: boolean; sectors: any[]; alerts: string[];
};

// ---- portfolio ----
export const portfolio = {
  exposures: () => call<any[]>("/portfolio/api/portfolio/exposures", "GET"),
  register: (ref: string, daysPastDue: number, actor: string) =>
    call<any>(`/portfolio/api/portfolio/exposures/${ref}/register`, "POST", { daysPastDue }, actor),
  ecl: (ref: string, actor: string) =>
    call<any>(`/portfolio/api/portfolio/exposures/${ref}/ecl`, "POST", undefined, actor),
  summary: () => call<PortfolioSummary>("/portfolio/api/portfolio/summary", "GET"),
  concentration: (j: string) => call<ConcentrationView>(`/portfolio/api/portfolio/concentration?jurisdiction=${j}`, "GET"),
  concentrationMulti: (j: string) => call<MultiDimConcentrationView>(`/portfolio/api/portfolio/concentration/multi?jurisdiction=${j}`, "GET"),
  concentrationStress: (j: string, body: any, actor: string) =>
    call<ConcentrationStressResult>(`/portfolio/api/portfolio/concentration/stress?jurisdiction=${j}`, "POST", body, actor),
  stress: () => call<StressResult>("/portfolio/api/portfolio/stress", "GET"),
  scan: (ref: string, actor: string) =>
    call<any[]>(`/portfolio/api/portfolio/exposures/${ref}/ews/scan`, "POST", undefined, actor),
  scanAll: (actor: string) => call<any[]>("/portfolio/api/portfolio/ews/scan-all", "POST", undefined, actor),
  watchlist: () => call<any[]>("/portfolio/api/portfolio/ews/watchlist", "GET"),
  monitorSweepAll: (actor: string) =>
    call<any[]>("/portfolio/api/portfolio/monitoring/sweep", "POST", undefined, actor),
  disposition: (id: number, status: string, actor: string) =>
    call<any>(`/portfolio/api/portfolio/ews/${id}/disposition`, "POST", { status }, actor),
  /** [UI foundation] READ the deal's EWS signals (no scan — opening a screen must not POST). */
  signals: (ref: string) => call<any[]>(`/portfolio/api/portfolio/exposures/${ref}/ews`, "GET"),
  ingestCoreBanking: (ref: string, envelope: any, actor: string) =>
    call<any>(`/portfolio/api/portfolio/exposures/${ref}/ingest/core-banking`, "POST", envelope, actor),
  rarocSnapshot: (ref: string, actor: string) =>
    call<any>(`/portfolio/api/portfolio/exposures/${ref}/raroc/snapshot`, "POST", undefined, actor),
  rarocCompute: (ref: string, period: string, realisedProvisionDelta: number, actor: string) =>
    call<any>(`/portfolio/api/portfolio/exposures/${ref}/raroc/compute?period=${encodeURIComponent(period)}&realisedProvisionDelta=${realisedProvisionDelta}`,
      "POST", undefined, actor),
  rarocHistory: (ref: string) => call<any[]>(`/portfolio/api/portfolio/exposures/${ref}/raroc`, "GET"),
  rarocVariance: () => call<any>("/portfolio/api/portfolio/raroc/variance", "GET"),
  // working-capital drawing-power monitoring (D-RBI; advisory, deterministic)
  drawingPower: (ref: string, body: any, actor: string) =>
    call<any>(`/portfolio/api/portfolio/exposures/${ref}/drawing-power`, "POST", body, actor),
  drawingPowerHistory: (ref: string, facilityRef?: string) =>
    call<any[]>(`/portfolio/api/portfolio/exposures/${ref}/drawing-power` + (facilityRef ? `?facilityRef=${facilityRef}` : ""), "GET"),
};

// ---- peer-cohort benchmarking (cross-cutting; deterministic statistics over the booked book) ----
// One engine surfaced on many screens (Risk Lab · Pricing Lab · Credit Proposal). It benchmarks a
// subject against comparable BOOKED exposures — advisory + deterministic, never a figure of record.
// Metric keys: pd, lgd, rwaDensity, ead, raroc, rate. pd/lgd/rwaDensity/raroc/rate are FRACTIONS;
// ead is an amount. `subjectPercentile` is 0–100 (e.g. 62 → "P62").
export type PeerMetricStat = {
  metric: string; label: string;
  p25: number; p50: number; p75: number; mean: number; count: number;
  subjectValue: number | null; subjectPercentile: number | null;
};
export type PeerGradeShare = { grade: string; count: number; pct: number };
export type PeerBenchmarkView = {
  subjectRef: string | null;
  basis: "SEGMENT+SECTOR" | "SEGMENT" | "ALL_BOOKED" | string;
  segment: string | null; sector: string | null;
  cohortSize: number;
  gradeMix: PeerGradeShare[];
  metrics: PeerMetricStat[];
  advisory: boolean; note: string;
  /**
   * The EAD metric's ONE currency (the subject's own, else the book reporting currency), each peer's EAD
   * converted at limit-service's governed FX (`eadBasis`, `fxSnapshot`); a peer with no governed rate is left
   * out of that metric. Its `subjectPercentile` is null when the subject's currency is unknown, and
   * `warnings` says why. Absent on a service that predates the rule (currency basis not stated).
   */
  eadCurrency?: string | null; eadBasis?: BookCurrencyBasis | null;
  fxSnapshot?: BookFxEvidence | null; warnings?: string[] | null;
};
// Subject metrics for a PRE-BOOKING (ad-hoc) benchmark. Segment is the only hard requirement;
// null / undefined / blank / non-finite values are omitted from the query string.
export type PeerAdhocParams = {
  segment: string;
  sector?: string | null;
  grade?: string | null;
  pd?: number | null;
  lgd?: number | null;
  ead?: number | null;
  rwa?: number | null;
  raroc?: number | null;
  rate?: number | null;
  excludeRef?: string | null;
};
export const peers = {
  // Benchmark a BOOKED subject — cohort keys + metrics auto-filled from the book.
  forDeal: (reference: string) =>
    call<PeerBenchmarkView>(`/portfolio/api/peers/${encodeURIComponent(reference)}`, "GET"),
  // Benchmark a PRE-BOOKING subject from supplied metrics (segment required; blanks omitted).
  adhoc: (params: PeerAdhocParams) => {
    const q = new URLSearchParams();
    q.set("segment", params.segment);
    const put = (k: string, v: unknown) => {
      if (v === undefined || v === null) return;
      if (typeof v === "number") { if (Number.isFinite(v)) q.set(k, String(v)); return; }
      const s = String(v).trim();
      if (s) q.set(k, s);
    };
    put("sector", params.sector);
    put("grade", params.grade);
    put("pd", params.pd);
    put("lgd", params.lgd);
    put("ead", params.ead);
    put("rwa", params.rwa);
    put("raroc", params.raroc);
    put("rate", params.rate);
    put("excludeRef", params.excludeRef);
    return call<PeerBenchmarkView>(`/portfolio/api/peers?${q.toString()}`, "GET");
  },
};

// ---- mis / reports / 360 dashboards ----
export const mis = {
  dashboard: () => call<any>("/portfolio/api/mis/dashboard", "GET"),
  composition: () => call<BookComposition>("/portfolio/api/mis/composition", "GET"),
  rarocVariance: () => call<any>("/portfolio/api/mis/raroc-variance", "GET"),
  pipelineAgeing: () => call<any>("/portfolio/api/mis/pipeline-ageing", "GET"),
  eclByStage: () => call<EclByStage>("/portfolio/api/mis/ecl-by-stage", "GET"),
  watchlist: () => call<any>("/portfolio/api/mis/watchlist", "GET"),
  customer360: (ref: string) => call<any>(`/portfolio/api/mis/customer360/${ref}`, "GET"),
  // Roadmap D2: the obligor's core-banking account conduct (every account / period verbatim; stated:false when none).
  accountConduct: (counterpartyRef: string) =>
    call<any>(`/portfolio/api/portfolio/conduct/obligors/${encodeURIComponent(counterpartyRef)}`, "GET"),
  portfolio360: () => call<Portfolio360>("/portfolio/api/mis/portfolio360", "GET"),
};

// ---- corrective action plan (CAP) ----
export const cap = {
  raise: (body: any, actor: string) => call<any>("/portfolio/api/cap/actions", "POST", body, actor),
  respond: (id: number, body: any, actor: string) => call<any>(`/portfolio/api/cap/actions/${id}/respond`, "POST", body, actor),
  close: (id: number, body: any, actor: string) => call<any>(`/portfolio/api/cap/actions/${id}/close`, "POST", body, actor),
  escalate: (id: number, body: any, actor: string) => call<any>(`/portfolio/api/cap/actions/${id}/escalate`, "POST", body, actor),
  forApp: (ref: string) => call<any[]>(`/portfolio/api/cap/${ref}`, "GET"),
  inbox: (status?: string, owner?: string) => {
    const q = owner ? `?owner=${owner}` : status ? `?status=${status}` : "";
    return call<any[]>("/portfolio/api/cap/inbox" + q, "GET");
  },
  sweep: (actor: string) => call<any>("/portfolio/api/cap/sweep", "POST", undefined, actor),
};

// ---- unified exception / tickler register (U7) ----
export const exceptions = {
  rollup: (subjectRef?: string) =>
    call<any>("/portfolio/api/exceptions/rollup" + (subjectRef ? `?subjectRef=${encodeURIComponent(subjectRef)}` : ""), "GET"),
  ticklers: (q?: { status?: string; subjectRef?: string }) => {
    const p = new URLSearchParams();
    if (q?.status) p.set("status", q.status);
    if (q?.subjectRef) p.set("subjectRef", q.subjectRef);
    const qs = p.toString();
    return call<any[]>("/portfolio/api/exceptions/ticklers" + (qs ? `?${qs}` : ""), "GET");
  },
  create: (body: any, actor: string) => call<any>("/portfolio/api/exceptions/ticklers", "POST", body, actor),
  assign: (ref: string, toActor: string, actor: string) =>
    call<any>(`/portfolio/api/exceptions/ticklers/${ref}/assign`, "POST", { toActor }, actor),
  resolve: (ref: string, note: string, actor: string) =>
    call<any>(`/portfolio/api/exceptions/ticklers/${ref}/resolve`, "POST", { note }, actor),
};

// ---- monitoring artifacts (post-disbursement; ONE lifecycle, master-driven) ----
export const monitoringArtifacts = {
  list: (q?: { subjectRef?: string; status?: string; type?: string }) => {
    const p = new URLSearchParams();
    if (q?.subjectRef) p.set("subjectRef", q.subjectRef);
    if (q?.status) p.set("status", q.status);
    if (q?.type) p.set("type", q.type);
    const qs = p.toString();
    return call<any[]>("/portfolio/api/monitoring/artifacts" + (qs ? `?${qs}` : ""), "GET");
  },
  get: (ref: string) => call<any>(`/portfolio/api/monitoring/artifacts/${ref}`, "GET"),
  create: (body: any, actor: string) =>
    call<any>("/portfolio/api/monitoring/artifacts", "POST", body, actor),
  updateSections: (ref: string, sections: any, actor: string) =>
    call<any>(`/portfolio/api/monitoring/artifacts/${ref}/sections`, "PUT", { sections }, actor),
  submit: (ref: string, actor: string) =>
    call<any>(`/portfolio/api/monitoring/artifacts/${ref}/submit`, "POST", undefined, actor),
  review: (ref: string, notes: string, actor: string) =>
    call<any>(`/portfolio/api/monitoring/artifacts/${ref}/review`, "POST", { notes }, actor),
  approve: (ref: string, notes: string, actor: string) =>
    call<any>(`/portfolio/api/monitoring/artifacts/${ref}/approve`, "POST", { notes }, actor),
  authorize: (ref: string, notes: string, actor: string) =>
    call<any>(`/portfolio/api/monitoring/artifacts/${ref}/authorize`, "POST", { notes }, actor),
  vendorRfq: (ref: string, vendorId: string, question: string, actor: string) =>
    call<any>(`/portfolio/api/monitoring/artifacts/${ref}/vendor-rfq`, "POST", { vendorId, question }, actor),
};

// ---- escrow monitoring (record surface; deterministic budget-vs-actual + RAG) ----
export const escrow = {
  list: (subjectRef?: string) =>
    call<any[]>("/portfolio/api/escrow/accounts" + (subjectRef ? `?subjectRef=${encodeURIComponent(subjectRef)}` : ""), "GET"),
  get: (ref: string) => call<any>(`/portfolio/api/escrow/accounts/${ref}`, "GET"),
  create: (body: any, actor: string) => call<any>("/portfolio/api/escrow/accounts", "POST", body, actor),
  addBudgetLine: (ref: string, body: any, actor: string) =>
    call<any>(`/portfolio/api/escrow/accounts/${ref}/budget-lines`, "POST", body, actor),
  budgetHistory: (ref: string) => call<any[]>(`/portfolio/api/escrow/accounts/${ref}/budget-lines`, "GET"),
  postTransaction: (ref: string, body: any, actor: string) =>
    call<any>(`/portfolio/api/escrow/accounts/${ref}/transactions`, "POST", body, actor),
  transactions: (ref: string) => call<any[]>(`/portfolio/api/escrow/accounts/${ref}/transactions`, "GET"),
  budgetVsActual: (ref: string) => call<any>(`/portfolio/api/escrow/accounts/${ref}/budget-vs-actual`, "GET"),
};

// ---- global / combined cash-flow (relationship consolidated debt-service; deterministic) ----
export const globalCashflow = {
  list: (groupReference?: string) =>
    call<any[]>("/portfolio/api/portfolio/global-cashflow"
      + (groupReference ? `?groupReference=${encodeURIComponent(groupReference)}` : ""), "GET"),
  get: (gcfRef: string) => call<any>(`/portfolio/api/portfolio/global-cashflow/${gcfRef}`, "GET"),
  assemble: (groupReference: string, actor: string) =>
    call<any>("/portfolio/api/portfolio/global-cashflow", "POST", { groupReference }, actor),
};

// ---- CAD ----
export const cad = {
  initiate: (body: any, actor: string) => call<any>("/decision/api/cad/cases", "POST", body, actor),
  inbox: (status?: string) => call<any[]>("/decision/api/cad/cases" + (status ? `?status=${status}` : ""), "GET"),
  view: (id: number) => call<any>(`/decision/api/cad/cases/${id}`, "GET"),
  updateItem: (id: number, body: any, actor: string) => call<any>(`/decision/api/cad/items/${id}`, "POST", body, actor),
  raiseDeviation: (itemId: number, body: any, actor: string) =>
    call<any>(`/decision/api/cad/items/${itemId}/deviation`, "POST", body, actor),
  decideDeviation: (devId: number, body: any, actor: string) =>
    call<any>(`/decision/api/cad/deviations/${devId}/decision`, "POST", body, actor),
  complete: (id: number, actor: string) => call<any>(`/decision/api/cad/cases/${id}/complete`, "POST", undefined, actor),
  limitRelease: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/cad/cases/${id}/limit-release`, "POST", body, actor),
  // ---- [UI foundation] CAD document verification (capability cad-doc-ai; no SoD server-side) ----
  verifyDoc: (caseId: number, itemId: number,
              body: { verificationType?: string; docText?: string; claimedSignatory?: string;
                      specimenSignatory?: string; mandatoryFields?: string[] },
              actor: string) =>
    call<any>(`/decision/api/cad/cases/${caseId}/items/${itemId}/verify-doc`, "POST", body, actor),
  docVerifications: (caseId: number) => call<any[]>(`/decision/api/cad/cases/${caseId}/doc-verifications`, "GET"),
  docVerification: (id: number) => call<any>(`/decision/api/cad/doc-verifications/${id}`, "GET"),
  acceptVerification: (id: number, note: string | undefined, actor: string) =>
    call<any>(`/decision/api/cad/doc-verifications/${id}/accept`, "POST", { note }, actor),
  rejectVerification: (id: number, note: string | undefined, actor: string) =>
    call<any>(`/decision/api/cad/doc-verifications/${id}/reject`, "POST", { note }, actor),
};

// ---- MOE / mortgage security perfection ----
export const perfection = {
  list: (subjectRef?: string, status?: string) => {
    const q = [subjectRef ? `subjectRef=${encodeURIComponent(subjectRef)}` : "", status ? `status=${status}` : ""]
      .filter(Boolean).join("&");
    return call<any[]>("/decision/api/perfection/cases" + (q ? `?${q}` : ""), "GET");
  },
  create: (body: any, actor: string) => call<any>("/decision/api/perfection/cases", "POST", body, actor),
  view: (perfRef: string) => call<any>(`/decision/api/perfection/cases/${perfRef}`, "GET"),
  complete: (perfRef: string, stepKey: string, body: any, actor: string) =>
    call<any>(`/decision/api/perfection/cases/${perfRef}/steps/${stepKey}/complete`, "POST", body, actor),
  waive: (perfRef: string, stepKey: string, body: any, actor: string) =>
    call<any>(`/decision/api/perfection/cases/${perfRef}/steps/${stepKey}/waive`, "POST", body, actor),
  vendorRfq: (perfRef: string, stepKey: string, body: any, actor: string) =>
    call<any>(`/decision/api/perfection/cases/${perfRef}/steps/${stepKey}/vendor-rfq`, "POST", body, actor),
};

// ---- document execution workflow + signatory matrix (CLoM R1-14 / F73-F74) ----
export const execution = {
  list: (subjectRef?: string) =>
    call<any[]>("/decision/api/execution/packages" + (subjectRef ? `?subjectRef=${encodeURIComponent(subjectRef)}` : ""), "GET"),
  view: (execRef: string) => call<any>(`/decision/api/execution/packages/${execRef}`, "GET"),
  create: (body: any, actor: string) => call<any>("/decision/api/execution/packages", "POST", body, actor),
  addSignatory: (execRef: string, docId: number, body: any, actor: string) =>
    call<any>(`/decision/api/execution/packages/${execRef}/documents/${docId}/signatories`, "POST", body, actor),
  sign: (execRef: string, docId: number, sigId: number, actor: string) =>
    call<any>(`/decision/api/execution/packages/${execRef}/documents/${docId}/signatories/${sigId}/sign`, "POST", undefined, actor),
  setStatus: (execRef: string, docId: number, body: any, actor: string) =>
    call<any>(`/decision/api/execution/packages/${execRef}/documents/${docId}/status`, "POST", body, actor),
  defer: (execRef: string, docId: number, body: any, actor: string) =>
    call<any>(`/decision/api/execution/packages/${execRef}/documents/${docId}/defer`, "POST", body, actor),
  waive: (execRef: string, docId: number, body: any, actor: string) =>
    call<any>(`/decision/api/execution/packages/${execRef}/documents/${docId}/waive`, "POST", body, actor),
};

// ---- MER (monitoring of exceptions & renewals) ----
export const mer = {
  generateFromCad: (caseId: number, owner: string, actor: string) =>
    call<any[]>(`/decision/api/mer/generate/from-cad/${caseId}?owner=${encodeURIComponent(owner)}`, "POST", undefined, actor),
  raise: (body: any, actor: string) => call<any>("/decision/api/mer/raise", "POST", body, actor),
  forApp: (ref: string) => call<any[]>(`/decision/api/mer/${ref}`, "GET"),
  inbox: (owner?: string, status?: string) => {
    const q = [owner ? `owner=${encodeURIComponent(owner)}` : "", status ? `status=${status}` : ""].filter(Boolean).join("&");
    return call<any[]>("/decision/api/mer/inbox" + (q ? `?${q}` : ""), "GET");
  },
  summary: (ref?: string) => call<any>("/decision/api/mer/summary" + (ref ? `?reference=${ref}` : ""), "GET"),
  submit: (id: number, body: any, actor: string) => call<any>(`/decision/api/mer/${id}/submit`, "POST", body, actor),
  verify: (id: number, body: any, actor: string) => call<any>(`/decision/api/mer/${id}/verify`, "POST", body, actor),
  waive: (id: number, body: any, actor: string) => call<any>(`/decision/api/mer/${id}/waive`, "POST", body, actor),
  sweep: (actor: string) => call<any>("/decision/api/mer/sweep", "POST", undefined, actor),
  upcoming: (days: number) => call<any[]>(`/decision/api/mer/upcoming?days=${days}`, "GET"),
  sendReminders: (days: number, actor: string) => call<any>(`/decision/api/mer/reminders/send?days=${days}`, "POST", undefined, actor),
};

// ---- SRM (structured review / renewal — built on the Noting engine) ----
export const srm = {
  list: (subjectRef?: string) =>
    call<any[]>("/decision/api/srm/reviews" + (subjectRef ? `?subjectRef=${encodeURIComponent(subjectRef)}` : ""), "GET"),
  get: (id: number) => call<any>(`/decision/api/srm/reviews/${id}`, "GET"),
  create: (body: any, actor: string) => call<any>("/decision/api/srm/reviews", "POST", body, actor),
  markItem: (id: number, code: string, done: boolean, actor: string) =>
    call<any>(`/decision/api/srm/reviews/${id}/checklist/${encodeURIComponent(code)}`, "POST", { done }, actor),
  submitNoting: (id: number, actor: string) =>
    call<any>(`/decision/api/srm/reviews/${id}/submit-noting`, "POST", undefined, actor),
  refresh: (id: number, actor: string) =>
    call<any>(`/decision/api/srm/reviews/${id}/refresh`, "POST", undefined, actor),
};

// ---- limit management ----
/**
 * GET /limits/api/limits/by-application/{ref}/release-status (LimitService.releaseStatus): the
 * release posture of a deal's limit tree. `releaseRequiredNodes` > 0 only when the tree was built
 * SANCTIONED because the limit pack's release_required_for_utilisation was on; with it off (the
 * default) every node is built ACTIVE and utilisation is not gated by a release. `releasedBy` lists
 * the distinct releasers. limit-service now also returns `releasedAt` (the LATEST node release instant,
 * NULL when nothing was released — always so on a tree built ACTIVE) and `nodes` (each node's own
 * releaseRequired / releasedBy / releasedAt as stored); both are optional here, so a read from an older
 * limit-service — which carries no release time — still types, and a reader must treat an absent key as
 * NOT STATED, never as "never released".
 */
export type LimitReleaseStatus = {
  applicationRef: string;
  totalNodes: number;
  releaseRequiredNodes: number;
  awaitingRelease: number;
  /** True only when release was required and nothing still awaits it. */
  released: boolean;
  byStatus: Record<string, number>;
  releasedBy: string[];
  /** ISO-8601 latest node release; null = no node released; absent = not stated by this limit-service. */
  releasedAt?: string | null;
  /** Per node, as stored (null where not stored); absent = not stated by this limit-service. */
  nodes?: LimitReleaseNode[];
};
/** One node of the release-status read's `nodes` (LimitService.releaseStatus). */
export type LimitReleaseNode = {
  reference: string;
  level: number;
  code: string;
  status: string;
  releaseRequired: boolean | null;
  releasedBy: string | null;
  releasedAt: string | null;
};

export const limits = {
  build: (ref: string, actor: string) => call<any>(`/limits/api/limits/build/${ref}`, "POST", undefined, actor),
  releaseStatus: (ref: string) =>
    call<LimitReleaseStatus>(`/limits/api/limits/by-application/${ref}/release-status`, "GET"),
  view: (cif: string) => call<any>(`/limits/api/limits/view?cif=${cif}`, "GET"),
  exposure: (cif: string) => call<any>(`/limits/api/limits/${cif}/exposure`, "GET"),
  ledger: (cif: string) => call<any[]>(`/limits/api/limits/${cif}/ledger`, "GET"),
  utilise: (body: any, actor: string) => call<any>("/limits/api/limits/utilise", "POST", body, actor),
  validate: (cif: string, line: string, amount: number) =>
    call<any>(`/limits/api/limits/validate?cif=${cif}&line=${line}&amount=${amount}`, "POST"),
  freeze: (id: number, body: any, actor: string) => call<any>(`/limits/api/limits/${id}/freeze`, "POST", body, actor),
  unfreeze: (id: number, actor: string) => call<any>(`/limits/api/limits/${id}/unfreeze`, "POST", undefined, actor),
  countries: () => call<any[]>("/limits/api/limits/countries", "GET"),
  countryView: (country: string) => call<any>(`/limits/api/limits/country/${country}`, "GET"),
  upsertCountry: (body: any, actor: string) => call<any>("/limits/api/limits/country", "POST", body, actor),
  upsertDept: (body: any, actor: string) => call<any>("/limits/api/limits/department", "POST", body, actor),
  pendingFi: () => call<any[]>("/limits/api/limits/fi/transactions/pending", "GET"),
  submitFi: (body: any, actor: string) => call<any>("/limits/api/limits/fi/transactions", "POST", body, actor),
  decideFi: (id: number, body: any, actor: string) =>
    call<any>(`/limits/api/limits/fi/transactions/${id}/decision`, "POST", body, actor),
  // ---- EOD batch (FX refresh · revaluation · reconciliation) ----
  eodFx: () => call<any>("/limits/api/limits/eod/fx", "GET"),
  eodRefreshFx: (body: any, actor: string) => call<any>("/limits/api/limits/eod/fx/refresh", "POST", body, actor),
  eodRun: (actor: string) => call<any>("/limits/api/limits/eod/run", "POST", undefined, actor),
  eodRuns: () => call<any[]>("/limits/api/limits/eod/runs", "GET"),
  eodRunDetail: (id: number) => call<any>(`/limits/api/limits/eod/runs/${id}`, "GET"),
};

// ---- covenant tracking workflow ----
export const tracking = {
  init: (body: any, actor: string) => call<any[]>("/decision/api/covenants/tracking/init", "POST", body, actor),
  list: (ref: string) => call<any[]>(`/decision/api/covenants/tracking/${ref}`, "GET"),
  runDue: (ref: string, actor: string) => call<any[]>(`/decision/api/covenants/tracking/${ref}/run-due`, "POST", undefined, actor),
  upcoming: (days: number) => call<any[]>(`/decision/api/covenants/tracking/upcoming?days=${days}`, "GET"),
  /** Book-wide BREACHED / OVERDUE schedules (read-only; remediation stays human-gated). */
  breaches: () => call<any[]>("/decision/api/covenants/tracking/breaches", "GET"),
  sendAlerts: (days: number, actor: string) => call<any>(`/decision/api/covenants/tracking/alerts/send?days=${days}`, "POST", undefined, actor),
  requestExtension: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/tracking/schedules/${id}/request/extension`, "POST", body, actor),
  requestWaiver: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/tracking/schedules/${id}/request/waiver`, "POST", body, actor),
  freeze: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/tracking/schedules/${id}/freeze-accounts`, "POST", body, actor),
  decide: (actionId: number, body: any, actor: string) =>
    call<any>(`/decision/api/covenants/tracking/actions/${actionId}/decision`, "POST", body, actor),
  actions: (id: number) => call<any[]>(`/decision/api/covenants/tracking/schedules/${id}/actions`, "GET"),
};

// ---- credit-initiation (prospect lifecycle) ----
export type OwnershipMode = "ASSIGN" | "CLAIM" | "REASSIGN";
/** A pending ownership transfer and who may decide it (counterparty-service PendingTransferView). */
export type PendingTransfer = {
  id: number; counterpartyId: number; counterpartyReference?: string | null; legalName?: string | null;
  mode: OwnershipMode; fromRm?: string | null; toRm: string; reason?: string | null; batchRef?: string | null;
  requestedBy?: string | null; requestedAt?: string | null; note?: string | null;
  deciderActors: string[]; deciderRoles: string[]; barredActors: string[]; decider: string;
};
export type BookReassignResult = {
  batchRef: string; fromRm: string; toRm: string; reason: string; count: number; assignments: any[]; superseded: number[];
};
/** Plain words for a reassignment reason code. */
export const OWNERSHIP_REASONS: Record<string, string> = {
  RM_UNAVAILABLE: "The RM is unavailable",
  RM_LEFT_ORGANISATION: "The RM has left the organisation",
  PORTFOLIO_REBALANCE: "Portfolio rebalance",
};

export const initiation = {
  createProspect: (body: any, actor: string) => call<any>("/counterparty/api/initiation/prospects", "POST", body, actor),
  dedup: (id: number) => call<any>(`/counterparty/api/initiation/prospects/${id}/dedup`, "GET"),
  negative: (id: number) => call<any>(`/counterparty/api/initiation/prospects/${id}/negative-check`, "GET"),
  summary: (id: number) => call<any>(`/counterparty/api/initiation/prospects/${id}/summary`, "GET"),
  decide: (id: number, body: any, actor: string) => call<any>(`/counterparty/api/initiation/prospects/${id}/decision`, "POST", body, actor),
  approve: (id: number, actor: string) => call<any>(`/counterparty/api/initiation/prospects/${id}/approve`, "POST", undefined, actor),
  fetchCheck: (id: number, body: any, actor: string) => call<any>(`/counterparty/api/initiation/prospects/${id}/checks/fetch`, "POST", body, actor),
  // Convenience over fetchCheck: fetch one source-system check (defaults to CREDIT_BUREAU;
  // server derives entityName/entityType from the counterparty when omitted).
  fetchChecks: (prospectId: number, actor: string, body: any = { checkType: "CREDIT_BUREAU" }) =>
    call<any>(`/counterparty/api/initiation/prospects/${prospectId}/checks/fetch`, "POST", body, actor),
  refreshCheck: (checkId: number, actor: string) => call<any>(`/counterparty/api/initiation/checks/${checkId}/refresh`, "POST", undefined, actor),
  checks: (id: number) => call<any[]>(`/counterparty/api/initiation/prospects/${id}/checks`, "GET"),
  // CRM as system-of-record: a pull creates a GOVERNED PROSPECT (never an approved obligor);
  // dedup + idempotency guarantee no duplicate; a negative-list hit is flagged, never auto-approved.
  pullBorrower: (body: any, actor: string) =>
    call<any>("/counterparty/api/initiation/ingest/crm/pull-borrower", "POST", body ?? {}, actor),
  pullBatch: (body: any, actor: string) =>
    call<any>("/counterparty/api/initiation/ingest/crm/pull-batch", "POST", body ?? {}, actor),
  suggestGroup: (id: number, actor: string) =>
    call<any>(`/counterparty/api/initiation/counterparties/${id}/group/suggest`, "POST", undefined, actor),
  createGroup: (body: any, actor: string) =>
    call<any>("/counterparty/api/initiation/groups", "POST", body, actor),
  tagToGroup: (counterpartyId: number, groupId: number, actor: string) =>
    call<any>(`/counterparty/api/initiation/counterparties/${counterpartyId}/group/${groupId}`,
              "POST", undefined, actor),
  // ui-contract: allow optional-read — legacy helper kept for its callers; new code reads groups and renders AsyncState
  listGroups: () => call<any[]>("/counterparty/api/initiation/groups", "GET").catch(() => []),
  // ---- RM ownership. ASSIGN: the owning RM hands over, the receiving RM accepts. CLAIM: an RM asks to take over,
  // the owning RM or an RM head accepts (never the claimer). REASSIGN: an RM head moves it (owner unavailable / left,
  // reason required), the receiving RM accepts. The RM of record is who may withdraw the counterparty's deals.
  requestOwnership: (counterpartyId: number, body: { toRm: string; mode?: OwnershipMode; note?: string; reason?: string }, actor: string) =>
    call<any>(`/counterparty/api/initiation/counterparties/${counterpartyId}/ownership/request`, "POST", body, actor),
  /** Accept or reject one pending transfer. The server takes no note on this decision. */
  decideOwnership: (assignmentId: number, accept: boolean, actor: string) =>
    call<any>(`/counterparty/api/initiation/ownership/${assignmentId}/decision?accept=${accept}`, "POST", undefined, actor),
  ownership: (counterpartyId: number) =>
    call<any[]>(`/counterparty/api/initiation/counterparties/${counterpartyId}/ownership`, "GET"),
  /** An RM head moves every counterparty of an unavailable / departed RM to another RM, as one batch. */
  reassignBook: (body: { fromRm: string; toRm: string; reason: string; note?: string; counterpartyIds?: number[] }, actor: string) =>
    call<BookReassignResult>("/counterparty/api/initiation/ownership/reassign-book", "POST", body, actor),
  /** The receiving RM accepts or rejects a whole book reassignment. */
  decideOwnershipBatch: (batchRef: string, accept: boolean, actor: string) =>
    call<any>(`/counterparty/api/initiation/ownership/batch/${encodeURIComponent(batchRef)}/decision?accept=${accept}`, "POST", undefined, actor),
  /** Pending transfers — all, or only those `rm` may decide. */
  pendingOwnership: (rm?: string) =>
    call<PendingTransfer[]>(`/counterparty/api/initiation/ownership/pending${rm ? `?rm=${encodeURIComponent(rm)}` : ""}`, "GET"),
  ownershipPolicy: () =>
    call<{ reassignRoles: string[]; reasons: string[]; modes: string[] }>("/counterparty/api/initiation/ownership/policy", "GET"),
};

// ---- syndication agency: book · fee waterfall · agency reconciliation · feed ----
// (invitations + secondary transfers extend this object further down — kept
// as a single export so the lifecycle surface is one import in the UI.)

// ---- pre-disbursement: Condition Precedent register + Disbursement workflow ----
export const cps = {
  seed: (ref: string, actor: string) =>
    call<any[]>(`/decision/api/cps/${ref}/seed`, "POST", undefined, actor),
  register: (ref: string, facilityRef?: string) =>
    call<any[]>(`/decision/api/cps/${ref}${facilityRef ? `?facilityRef=${facilityRef}` : ""}`, "GET"),
  gate: (ref: string, facilityRef: string) =>
    call<any>(`/decision/api/cps/gate/${ref}/${facilityRef}`, "GET"),
  add: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/cps/${ref}`, "POST", body, actor),
  clear: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/cps/${id}/clear`, "POST", body, actor),
  waive: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/cps/${id}/waive`, "POST", body, actor),
  reject: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/cps/${id}/reject`, "POST", body, actor),
  // The declared CP configuration behind a facility's register (screens, sections, the four
  // per-condition axes) plus the resolution trace — LITERAL vs CANONICAL, jurisdiction row,
  // narrowing counterparty type. Pairs with cpConfig.screens below: one is what the template
  // DECLARES, the other is what the deal's register was SEEDED from, and they must agree.
  config: (ref: string, facilityRef: string) =>
    call<any>(`/decision/api/cps/${ref}/config?facilityRef=${facilityRef}`, "GET"),
  // Amend is refused 403 when the template declared editable=false; withdraw is refused 403 for a
  // mandatory or non-editable condition, and for a withdrawer who authored it or who requested an
  // in-flight drawdown on the facility. A screen should render those as server answers, never
  // pre-empt them with a disabled button alone.
  amend: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/cps/${id}/amend`, "POST", body, actor),
  withdraw: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/cps/${id}/withdraw`, "POST", body, actor),
  /** [UI foundation] Nudge the owners of open conditions. Returns { nudged }. */
  nudge: (ref: string, actor: string) =>
    call<{ nudged: number }>(`/decision/api/cps/${ref}/nudge`, "POST", undefined, actor),
};

// ---- CP_MASTER authoring: the maker's preview and the CHECKER's finding list ----
// `review` is the reason this exists: approving a pre-disbursement control from a raw JSON payload
// is not a control. It returns the same findings the submit gate computed, so a checker sees that
// two conditions share a code rather than diffing the payload by eye.
export const cpConfig = {
  analyse: (body: any) =>
    call<any>(`/config/api/cp-config/analyse`, "POST", body),
  review: (id: number) =>
    call<any>(`/config/api/cp-config/review/${id}`, "GET"),
  screens: (facilityType: string, counterpartyType?: string, jurisdiction?: string) => {
    const q = new URLSearchParams();
    if (counterpartyType) q.set("counterpartyType", counterpartyType);
    if (jurisdiction) q.set("jurisdiction", jurisdiction);
    const qs = q.toString();
    return call<any>(`/config/api/cp-config/screens/${facilityType}${qs ? `?${qs}` : ""}`, "GET");
  },
};

// ---- project-finance post-drawdown mechanics: milestones + reserves ----
export const pf = {
  milestones: (ref: string, facilityRef?: string) =>
    call<any[]>(`/decision/api/pf/${ref}/milestones${facilityRef ? `?facilityRef=${facilityRef}` : ""}`, "GET"),
  defineMilestone: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/pf/${ref}/milestones`, "POST", body, actor),
  certify: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/pf/milestones/${id}/certify`, "POST", body, actor),
  reserves: (ref: string) => call<any[]>(`/decision/api/pf/${ref}/reserves`, "GET"),
  defineReserve: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/pf/${ref}/reserves`, "POST", body, actor),
  fund: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/pf/reserves/${id}/fund`, "POST", body, actor),
  withdraw: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/pf/reserves/${id}/withdraw`, "POST", body, actor),
  gate: (ref: string, facilityRef: string, seq?: number) =>
    call<any>(`/decision/api/pf/gate/${ref}/${facilityRef}${seq != null ? `?milestoneSequence=${seq}` : ""}`, "GET"),
  waterfall: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/pf/${ref}/waterfall`, "POST", body, actor),
};

export const disbursement = {
  request: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/disbursement/${ref}/request`, "POST", body, actor),
  authorize: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/disbursement/${id}/authorize`, "POST", body, actor),
  release: (id: number, actor: string) =>
    call<any>(`/decision/api/disbursement/${id}/release`, "POST", undefined, actor),
  reject: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/disbursement/${id}/reject`, "POST", body, actor),
  amend: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/disbursement/${id}/amend`, "POST", body, actor),
  cancel: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/disbursement/${id}/cancel`, "POST", body, actor),
  reverse: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/disbursement/${id}/reverse`, "POST", body, actor),
  history: (ref: string, facilityRef?: string) =>
    call<any[]>(`/decision/api/disbursement/${ref}${facilityRef ? `?facilityRef=${facilityRef}` : ""}`, "GET"),
};

// ---- repayments (inbound money leg: schedule + maker-checker + connector) ----
export const repayments = {
  schedule: (ref: string, facilityRef: string, method = "EMI", frequency = "MONTHLY") =>
    call<any>(`/decision/api/repayments/${ref}/schedule?facilityRef=${facilityRef}&method=${method}&frequency=${frequency}`, "GET"),
  history: (ref: string, facilityRef?: string) =>
    call<any[]>(`/decision/api/repayments/${ref}${facilityRef ? `?facilityRef=${facilityRef}` : ""}`, "GET"),
  outstanding: (ref: string, facilityRef: string) =>
    call<any>(`/decision/api/repayments/${ref}/outstanding?facilityRef=${facilityRef}`, "GET"),
  record: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/repayments/${ref}/record`, "POST", body, actor),
  confirm: (id: number, actor: string) =>
    call<any>(`/decision/api/repayments/${id}/confirm`, "POST", undefined, actor),
  reject: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/repayments/${id}/reject`, "POST", body, actor),
};

export const syndication = {
  // discovery: ONLY the SYNDICATION-structured deals (reference · borrower · total commitment · #lenders)
  deals: () => call<any[]>("/origination/api/syndication/deals", "GET"),
  // agency: book / fee waterfall / agency reconciliation / feed
  book: (ref: string) => call<any>(`/origination/api/syndication/${ref}/book`, "GET"),
  allocate: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/syndication/${ref}/allocate`, "POST", body, actor),
  allocations: (ref: string) => call<any[]>(`/origination/api/syndication/${ref}/allocations`, "GET"),
  feed: (ref: string) => call<any>(`/origination/api/syndication/${ref}/feed`, "GET"),
  // invitations
  invite: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/syndication/${ref}/invitations`, "POST", body, actor),
  acceptInvitation: (id: number, actor: string) =>
    call<any>(`/origination/api/syndication/invitations/${id}/accept`, "POST", undefined, actor),
  declineInvitation: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/syndication/invitations/${id}/decline`, "POST", body, actor),
  withdrawInvitation: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/syndication/invitations/${id}/withdraw`, "POST", body, actor),
  invitations: (ref: string) =>
    call<any[]>(`/origination/api/syndication/${ref}/invitations`, "GET"),
  // secondary transfers
  proposeTransfer: (ref: string, body: any, actor: string) =>
    call<any>(`/origination/api/syndication/${ref}/transfers`, "POST", body, actor),
  settleTransfer: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/syndication/transfers/${id}/settle`, "POST", body, actor),
  rejectTransfer: (id: number, body: any, actor: string) =>
    call<any>(`/origination/api/syndication/transfers/${id}/reject`, "POST", body, actor),
  transfers: (ref: string) =>
    call<any[]>(`/origination/api/syndication/${ref}/transfers`, "GET"),
};

// ---- syndication Information Memoranda (IM workspace, gap #80) ----
// A versioned IM per syndicated deal: draft → circulate → finalise (or withdraw).
// finalise enforces SoD (403 if finaliser == creator). Sections are a free-text
// (markdown) map authored by named humans; every write forwards the X-Actor header.
export type SyndicationIm = {
  id: number;
  imRef: string;
  applicationRef: string;
  version: number;
  status: "DRAFT" | "CIRCULATED" | "FINAL" | "WITHDRAWN";
  sections: Record<string, string>;
  createdBy: string;
  createdAt: string;
  finalisedBy?: string;
};
// The backend stores each section as an object {title,content,order,source} and names
// the deal link `applicationReference`; the UI works in a flat {key: markdown} map, so
// normalise on the way in (keeps the screen code shape-agnostic to the wire format).
function normIm(im: any): SyndicationIm {
  const raw = (im && im.sections) || {};
  const sections: Record<string, string> = {};
  for (const k of Object.keys(raw)) {
    const v = raw[k];
    sections[k] = typeof v === "string" ? v : ((v && v.content) ?? "");
  }
  return { ...im, applicationRef: (im && (im.applicationReference ?? im.applicationRef)) ?? "", sections };
}
export const syndicationIm = {
  list: (reference: string) =>
    call<any[]>(`/origination/api/syndication/${encodeURIComponent(reference)}/im`, "GET").then((a) => (a ?? []).map(normIm)),
  get: (id: number) => call<any>(`/origination/api/syndication/im/${id}`, "GET").then(normIm),
  create: (reference: string, body: { title?: string }, actor: string) =>
    call<any>(`/origination/api/syndication/${encodeURIComponent(reference)}/im`, "POST", body, actor).then(normIm),
  section: (id: number, body: { key: string; content: string }, actor: string) =>
    call<any>(`/origination/api/syndication/im/${id}/section`, "POST", body, actor).then(normIm),
  circulate: (id: number, actor: string) =>
    call<any>(`/origination/api/syndication/im/${id}/circulate`, "POST", undefined, actor).then(normIm),
  finalise: (id: number, actor: string) =>
    call<any>(`/origination/api/syndication/im/${id}/finalise`, "POST", undefined, actor).then(normIm),
  withdraw: (id: number, actor: string) =>
    call<any>(`/origination/api/syndication/im/${id}/withdraw`, "POST", undefined, actor).then(normIm),
};

// ---- external customer / vendor portal (gap #23) ----
// A token-scoped, external-facing surface: read the RFI context (topic, question,
// message timeline), post a response, and upload a document. The token is the sole
// credential — an invalid/expired token returns a non-2xx that the caller surfaces
// as a clean message (never a crash). Writes forward the X-Actor header.
export type PortalMessage = { author: string; body: string; at: string };
export type PortalContext = {
  topic: string;
  question: string;
  status: string;
  deadline?: string;
  messages: PortalMessage[];
};
// The backend returns message authors as `from` (redacted to BANK/YOU) and the upload
// result as `filename`; normalise to the UI's {author}/{fileName} shape on the way in.
function normCtx(c: any): PortalContext {
  return {
    topic: c?.topic, question: c?.question, status: c?.status, deadline: c?.deadline,
    messages: ((c && c.messages) || []).map((m: any) => ({ author: m.from ?? m.author ?? "BANK", body: m.body, at: m.at })),
  };
}
// The token is the ONLY credential: every portal call goes out with neither Authorization nor
// X-Actor (callAnon), even when an internal session exists in this browser. The `actor` params are
// kept (and ignored) so existing callers compile unchanged.
/** Theme R: the portal's check question. `required: false` under the shipped provider `none`. */
export type PortalCaptcha = { provider: string; required: boolean; challengeId?: string; question?: string; expiresAt?: string };
function captchaHeader(t?: string): Record<string, string> | undefined {
  return t ? { "X-Captcha-Token": t } : undefined;
}
export const portal = {
  captcha: (token: string) =>
    callAnon<PortalCaptcha>(`/counterparty/api/portal/${encodeURIComponent(token)}/captcha`, "GET"),
  context: (token: string) =>
    callAnon<any>(`/counterparty/api/portal/${encodeURIComponent(token)}`, "GET").then(normCtx),
  respond: (token: string, message: string, _actor?: string, captchaToken?: string) =>
    callAnon<any>(`/counterparty/api/portal/${encodeURIComponent(token)}/respond`, "POST", { message },
      captchaHeader(captchaToken)).then(normCtx),
  upload: (token: string, file: File, _actor?: string, captchaToken?: string) => {
    const form = new FormData();
    form.append("file", file, file.name);
    return postFormAnon<any>(`/counterparty/api/portal/${encodeURIComponent(token)}/documents`, form,
      captchaHeader(captchaToken))
      .then((r) => ({ storedDocId: r?.storedDocId, fileName: r?.filename ?? r?.fileName }));
  },
};

// U3a: the bank's own application page (the first-party channel PORTAL). Anonymous like the RFI portal (callAnon:
// no Authorization, no X-Actor). The applicant's tracking code travels ONLY in request bodies, never in a URL; the
// check answer goes in X-Captcha-Token.
export type PortalApplicationForm = {
  jurisdictions: string[]; facilityTypes: string[]; facilityTypeEntry: "LIST" | "FREE_TEXT" | "NONE_TAKEN";
  facilityTypeNote?: string; segments: string[]; requiredDocuments: string[]; maxDocuments: number;
  maxDocumentBytes: number; captcha: { required: boolean; provider: string };
};
export type PortalApplicationView = {
  applicationRef: string; status: string; documentsRequired: string[];
  documents: { declaredType: string | null; status: string }[]; receivedAt: string | null;
};
export type PortalApplicationDocument = { fileName: string; declaredType: string; contentType: string; contentBase64: string };
export const portalApplication = {
  form: () => callAnon<PortalApplicationForm>("/origination/api/portal/applications/form", "GET"),
  captcha: (token: string) =>
    callAnon<PortalCaptcha>("/origination/api/portal/applications/captcha", "POST", { token }),
  submit: (body: Record<string, unknown>, captchaToken?: string) =>
    callAnon<PortalApplicationView>("/origination/api/portal/applications", "POST", body, captchaHeader(captchaToken)),
  status: (token: string) =>
    callAnon<PortalApplicationView>("/origination/api/portal/applications/status", "POST", { token }),
  /** Tier 2: a document still required, sent later (the code in the body, the check answer in the header). */
  moreDocuments: (token: string, documents: PortalApplicationDocument[], captchaToken?: string) =>
    callAnon<PortalApplicationView>("/origination/api/portal/applications/more-documents", "POST", { token, documents },
      captchaHeader(captchaToken)),
};

// ---- post-sanction facility amendments (DoA-routed) ----
export const amendments = {
  propose: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/amendments/${ref}/propose`, "POST", body, actor),
  approve: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/amendments/${id}/approve`, "POST", body, actor),
  reject: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/amendments/${id}/reject`, "POST", body, actor),
  history: (ref: string) => call<any[]>(`/decision/api/amendments/${ref}`, "GET"),
};

// ---- Theme Q servicing: schedule of record, simulator, closure, limit cancel, settlement, restructure links ----
const svc = (ref: string, fac: string) =>
  `/decision/api/servicing/${encodeURIComponent(ref)}/facilities/${encodeURIComponent(fac)}`;
const simQuery = (params: Record<string, string | number | undefined | null>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v != null && String(v).trim() !== "") q.set(k, String(v));
  return q.toString();
};
export const servicing = {
  status: (ref: string) => call<any>(`/decision/api/servicing/${encodeURIComponent(ref)}`, "GET"),
  simulate: (params: Record<string, string | number | undefined | null>) =>
    call<any>(`/decision/api/servicing/simulate?${simQuery(params)}`, "GET"),
  simulatePrintHtml: (params: Record<string, string | number | undefined | null>, actor: string) =>
    fetchText(`/decision/api/servicing/simulate/print?${simQuery(params)}`, actor),
  schedules: (ref: string, fac: string) => call<any[]>(`${svc(ref, fac)}/schedules`, "GET"),
  scheduleOfRecord: (ref: string, fac: string) => call<any>(`${svc(ref, fac)}/schedule-of-record`, "GET"),
  proposeSchedule: (ref: string, fac: string, body: any, actor: string) =>
    call<any>(`${svc(ref, fac)}/schedules`, "POST", body, actor),
  confirmSchedule: (id: number, actor: string) =>
    call<any>(`/decision/api/servicing/schedules/${id}/confirm`, "POST", {}, actor),
  rejectSchedule: (id: number, reason: string, actor: string) =>
    call<any>(`/decision/api/servicing/schedules/${id}/reject`, "POST", { reason }, actor),
  closureReadiness: (ref: string, fac: string) => call<any>(`${svc(ref, fac)}/closure-readiness`, "GET"),
  closures: (ref: string) => call<any[]>(`/decision/api/servicing/${encodeURIComponent(ref)}/closures`, "GET"),
  requestClosure: (ref: string, fac: string, body: { reason: string; note?: string }, actor: string) =>
    call<any>(`${svc(ref, fac)}/closure`, "POST", body, actor),
  approveClosure: (id: number, reason: string | undefined, actor: string) =>
    call<any>(`/decision/api/servicing/closures/${id}/approve`, "POST", { reason }, actor),
  rejectClosure: (id: number, reason: string, actor: string) =>
    call<any>(`/decision/api/servicing/closures/${id}/reject`, "POST", { reason }, actor),
  limitCancellations: (ref: string) =>
    call<any[]>(`/limits/api/limits/cancellations?applicationRef=${encodeURIComponent(ref)}`, "GET"),
  requestLimitCancel: (ref: string, fac: string, reason: string, actor: string) =>
    call<any>("/limits/api/limits/cancellations", "POST", { applicationRef: ref, facilityRef: fac, reason }, actor),
  approveLimitCancel: (id: number, reason: string | undefined, actor: string) =>
    call<any>(`/limits/api/limits/cancellations/${id}/approve`, "POST", { reason }, actor),
  rejectLimitCancel: (id: number, reason: string, actor: string) =>
    call<any>(`/limits/api/limits/cancellations/${id}/reject`, "POST", { reason }, actor),
  settlementQuotes: (ref: string, fac: string) => call<any[]>(`${svc(ref, fac)}/settlement-quotes`, "GET"),
  quoteSettlement: (ref: string, fac: string, settlementDate: string | undefined, actor: string) =>
    call<any>(`${svc(ref, fac)}/settlement-quotes`, "POST", { settlementDate: settlementDate || undefined }, actor),
  replayQuote: (id: number) => call<any>(`/decision/api/servicing/settlement-quotes/${id}/replay`, "GET"),
  quotePrintHtml: (id: number, actor: string) =>
    fetchText(`/decision/api/servicing/settlement-quotes/${id}/print`, actor),
  servicingAmendments: (ref: string, fac: string) => call<any[]>(`${svc(ref, fac)}/amendments`, "GET"),
  proposeServicingAmendment: (ref: string, fac: string,
                              body: { type: string; reasonCode: string; reason?: string; terms: any }, actor: string) =>
    call<any>(`${svc(ref, fac)}/amendments`, "POST", body, actor),
  // Theme Q A5: restructure links (origination). The link UI is not built yet; the client calls sit here for it.
  restructureLinks: (ref: string) =>
    call<any[]>(`/origination/api/applications/${encodeURIComponent(ref)}/restructure-links`, "GET"),
  createRestructureLink: (ref: string, fac: string,
                          body: { closesApplicationReference: string; closesFacilityRef: string; reason: string },
                          actor: string) =>
    call<any>(`/origination/api/applications/${encodeURIComponent(ref)}/facilities/${encodeURIComponent(fac)}`
      + "/restructure-links", "POST", body, actor),
  withdrawRestructureLink: (id: number, reason: string, actor: string) =>
    call<any>(`/origination/api/restructure-links/${id}/withdraw`, "POST", { reason }, actor),
};

// ---- client planning template (CPT) ----
export const cpt = {
  generate: (ref: string, body: any, actor: string) =>
    call<any>(`/decision/api/cpt/${ref}/generate`, "POST", body, actor),
  // ui-contract: allow optional-read — legacy helpers kept for Cpt.tsx until cpt-alignment moves it onto latestRaw / versionsRaw
  latest: (ref: string) => call<any>(`/decision/api/cpt/${ref}`, "GET").catch(() => null),
  // ui-contract: allow optional-read — see latest
  versions: (ref: string) => call<any[]>(`/decision/api/cpt/${ref}/versions`, "GET").catch(() => [] as any[]),
  /** The raw reads (errors propagate, so AsyncState can tell "none yet" from "couldn't load"). */
  latestRaw: (ref: string) => call<any>(`/decision/api/cpt/${ref}`, "GET"),
  versionsRaw: (ref: string) => call<any[]>(`/decision/api/cpt/${ref}/versions`, "GET"),
  review: (id: number, body: any, actor: string) =>
    call<any>(`/decision/api/cpt/templates/${id}/review`, "POST", body, actor),
};

// ---- groups · decisioning (advisory rollup + combined CP) ----
export const groups = {
  byReference: (ref: string) =>
    call<any>(`/counterparty/api/initiation/groups/by-reference/${ref}`, "GET"),
  exposureByReference: (ref: string) =>
    call<any>(`/counterparty/api/initiation/groups/by-reference/${ref}/exposure`, "GET"),
  insights: (ref: string, actor: string) =>
    call<any>(`/decision/api/decisions/groups/${ref}/insights`, "GET", undefined, actor),
  generateCombinedProposal: (ref: string, actor: string) =>
    call<any>(`/decision/api/decisions/groups/${ref}/combined-proposal/generate`,
              "POST", undefined, actor),
  combinedProposal: (ref: string) =>
    call<any>(`/decision/api/decisions/groups/${ref}/combined-proposal`, "GET"),
  combinedVersions: (ref: string) =>
    call<any[]>(`/decision/api/decisions/groups/${ref}/combined-proposal/versions`, "GET"),
};

// ---- master data (generic, maker-checker) ----
export const masters = {
  list: (type: string) => call<any[]>(`/config/api/masters/${type}`, "GET"),
  /** The ACTIVE record of one key (404 when there is none). */
  active: (type: string, key: string) => call<any>(`/config/api/masters/${type}/${encodeURIComponent(key)}`, "GET"),
  submit: (type: string, body: any, actor: string) => call<any>(`/config/api/masters/${type}`, "POST", body, actor),
  pending: () => call<any[]>("/config/api/masters/queue/pending", "GET"),
  // The checker's note travels as ?comment= (MasterController takes it on both decisions and puts
  // it on the audit trail); before, the note typed into the queue never left the browser.
  approve: (id: number, actor: string, comment?: string) =>
    call<any>(`/config/api/masters/records/${id}/approve${comment ? `?comment=${encodeURIComponent(comment)}` : ""}`, "POST", undefined, actor),
  reject: (id: number, actor: string, comment?: string) =>
    call<any>(`/config/api/masters/records/${id}/reject${comment ? `?comment=${encodeURIComponent(comment)}` : ""}`, "POST", undefined, actor),
};

// ---- Theme O: the caller's own UI language (config-service /api/preferences/me; no path names another actor) ----
export const preferences = {
  me: (actor: string) => call<any>("/config/api/preferences/me", "GET", undefined, actor),
  setLanguage: (language: string, actor: string) => call<any>("/config/api/preferences/me", "PUT", { language }, actor),
};

// ---- Theme O week 4: the default-language switch (config-service /api/languages/default-switch; maker ≠ checker) ----
export const languageDefault = {
  list: () => call<any>("/config/api/languages/default-switch", "GET"),
  request: (to: string, reason: string, actor: string) =>
    call<any>("/config/api/languages/default-switch", "POST", { to, reason }, actor),
  approve: (id: number, actor: string, comment?: string) =>
    call<any>(`/config/api/languages/default-switch/${id}/approve`, "POST", comment ? { comment } : {}, actor),
  reject: (id: number, comment: string, actor: string) =>
    call<any>(`/config/api/languages/default-switch/${id}/reject`, "POST", { comment }, actor),
};

// ---- copilot ----
export const copilot = {
  ask: (body: any, actor: string) => call<any>("/copilot/api/copilot/ask", "POST", body, actor),
  scope: (persona: string) => call<any>(`/copilot/api/copilot/scope?persona=${persona}`, "GET"),
};

// ---- workflow engine (lifecycle stage tracker + SLA) ----
export type WorkflowStage = {
  id: number; instanceId: number; ordinal: number; stageKey: string; label: string;
  autonomy: string; aiAllowed: boolean; humanGate: boolean; slaHours: number;
  status: string; enteredAt?: string; completedAt?: string;
  completedBy?: string; completedByType?: string; note?: string;
  slaDueAt?: string; slaBreached: boolean; blockedReason?: string;
  /** LIFECYCLE-PLAN §5: the stage's lifecycle role and how it was closed (null on a legacy row). */
  lifecycleRole?: string | null;
  completionBasis?: "MANUAL" | "GATE" | "CARRIED" | "JOIN" | "SWEEP" | "EVIDENCED" | "NOT_RECORDED" | string | null;
  /** The domain human the close is attributed to (distinct from completedBy, the SYSTEM recorder). */
  attributedTo?: string | null; attributedToKind?: "HUMAN" | "AI" | "SYSTEM" | string | null;
  evidenceKind?: string | null; evidenceRef?: string | null; evidencedAt?: string | null; rearmedAt?: string | null;
  slaBasis?: string | null;
};
/** workflow-service's owner verdict (LIFECYCLE-PLAN §5.11): computed there, quoted everywhere else. */
export type WorkflowOwnerVerdict = {
  basis: "NOT_TRACKED" | "CLOSED" | "LIVE_GATE" | "DOMAIN_ROW" | "STAGE_ROW" | "STAGE_QUEUE" | "NONE" | string;
  assignee?: string | null; queueKey?: string | null; taskRef?: string | null; taskType?: string | null;
  subjectType?: string | null; dedupeKey?: string | null; stageKey?: string | null; lifecycleRole?: string | null;
  gate?: { mode?: string | null; quorum?: number | null; votesCast?: number | null } | null;
  reason?: string | null;
};
/** The stage SLA workflow-service states for the current stage, with its basis. */
export type WorkflowStageSla = {
  stageKey?: string | null; lifecycleRole?: string | null; enteredAt?: string | null; slaHours?: number | null;
  slaDueAt?: string | null; slaBreached?: boolean | null; slaBasis?: "DECLARED" | "NO_SLA" | "GAP_BEHIND_ACT" | string | null;
};
/** GET /workflow/api/workflow/instances/{ref} `tracking`: whether the tracker follows the deal's evidence. */
export type WorkflowTracking = {
  followsEvidence: boolean; gapStageKey?: string | null; gapReason?: string | null;
  lastEvidenceAct?: string | null; lastEvidenceAt?: string | null; catchUpMode?: string | null;
  stageSla?: WorkflowStageSla | null; owner?: WorkflowOwnerVerdict | null;
};
/** GET /origination/api/applications/{ref}/lifecycle (LIFECYCLE-PLAN §3.2). */
export type ApplicationLifecycle = {
  applicationRef?: string; status: string; statusBasis?: string | null; statusDecisionId?: number | null;
  statusChangedAt?: string | null; statusAttributedTo?: string | null; derivedStatus?: string | null;
  derivedBasisDecisionId?: number | null; expectedEvent?: string | null; derivation?: string | null;
  derivationReason?: string | null; inSync?: boolean | null; rule?: string | null;
};
export type WorkflowInstance = {
  id: number; applicationReference: string; definitionCode?: string; definitionVersion?: number;
  jurisdiction?: string; segment?: string; currentStageKey?: string; status: string;
  startedAt?: string; completedAt?: string; slaBreached: boolean;
  lastEvidenceAct?: string | null; lastEvidenceAt?: string | null;
};
export type WorkflowView = {
  instance: WorkflowInstance; stages: WorkflowStage[]; transitions: any[];
  /** Absent on a pre-evidence workflow-service. */
  tracking?: WorkflowTracking | null;
};
export const workflow = {
  materialise: (applicationReference: string, jurisdiction: string, segment: string, actor: string) =>
    call<WorkflowInstance>("/workflow/api/workflow/instances", "POST",
                            { applicationReference, jurisdiction, segment }, actor),
  view: (ref: string) => call<WorkflowView>(`/workflow/api/workflow/instances/${ref}`, "GET"),
  active: () => call<WorkflowInstance[]>("/workflow/api/workflow/instances", "GET"),
  advance: (ref: string, stageKey: string, actorType: string, note: string, actor: string) =>
    call<WorkflowInstance>(`/workflow/api/workflow/instances/${ref}/advance`, "POST",
                            { stageKey, actorType, note }, actor),
  record: (ref: string, stageKey: string, actorType: string, note: string, actor: string) =>
    call<WorkflowInstance>(`/workflow/api/workflow/instances/${ref}/stages/${stageKey}/record`,
                            "POST", { actorType, note }, actor),
  block: (ref: string, stageKey: string, reason: string, actor: string) =>
    call<WorkflowStage>(`/workflow/api/workflow/instances/${ref}/stages/${stageKey}/block`,
                        "POST", { reason }, actor),
  unblock: (ref: string, stageKey: string, actor: string) =>
    call<WorkflowStage>(`/workflow/api/workflow/instances/${ref}/stages/${stageKey}/unblock`,
                        "POST", undefined, actor),
  slaBreaches: () => call<any[]>("/workflow/api/workflow/sla-breaches", "GET"),
  // ---- [UI foundation] governed transitions + committee gate (WorkflowController) ----
  /** Committee / approval gate state. stageKey defaults to decision-service's APPROVAL gate. */
  gate: (ref: string, stageKey = "APPROVAL") =>
    call<WorkflowGateView>(`/workflow/api/workflow/instances/${ref}/approval-gates/${stageKey}`, "GET"),
  /** Append-only history of every approval round on the gate (superseded rounds included). */
  gateHistory: (ref: string, stageKey = "APPROVAL") =>
    call<WorkflowApproval[]>(`/workflow/api/workflow/instances/${ref}/approval-gates/${stageKey}/history`, "GET"),
  /** `reasonCode`: an optional RETURN_REASON code (Theme K); left out of the body when none was chosen. */
  sendBack: (ref: string, body: { toStageKey: string; note: string; reasonCode?: string }, actor: string) =>
    call<WorkflowInstance>(`/workflow/api/workflow/instances/${ref}/send-back`, "POST", body, actor),
  withdraw: (ref: string, body: { note?: string }, actor: string) =>
    call<WorkflowInstance>(`/workflow/api/workflow/instances/${ref}/withdraw`, "POST", body, actor),
  /** Returns { flagged }. */
  slaSweep: (actor: string) =>
    call<{ flagged: number }>("/workflow/api/workflow/sla-sweep", "POST", undefined, actor),
  /** Returns { moved }. */
  autoMovementSweep: (actor: string) =>
    call<{ moved: number }>("/workflow/api/workflow/auto-movement/sweep", "POST", undefined, actor),
};
export type WorkflowApproval = {
  id: number; stageKey: string; entryStamp: number; approver: string; approverRole?: string;
  outcome: string; rationale?: string; conditions?: string; recordedAt?: string; superseded?: boolean;
  [k: string]: any;
};
export type WorkflowGateView = {
  applicationReference: string; stageKey: string; stageStatus: string; instanceStatus: string;
  armed: boolean; quorum: number; approvals: number; dissents: number; satisfied: boolean;
  excludedActor?: string | null; entryStamp?: number | null; slaDueAt?: string | null;
  slaBreached: boolean; blockedReason?: string | null; recordedApprovals: WorkflowApproval[];
};

// ---- self-service reporting (ad-hoc query builder over the book) ----
export type ReportColumn = { key: string; label: string; type: string; role: string };
export type ReportResult = {
  datasetKey: string; columns: ReportColumn[]; rows: any[][];
  totals: Record<string, any>; scannedRows: number; returnedRows: number;
  /** Theme M: each money measure's currency (a code, PER_ROW, MIXED or NOT_STATED), warnings, the reader's scope. */
  currencies?: Record<string, string>; warnings?: string[]; scope?: string; sources?: string[];
};
export type ReportDefinition = {
  title?: string; dataset: string; dimensions?: string[];
  measures?: { field: string; agg: string; as: string }[];
  filters?: { field: string; op: string; value: any }[];
  sort?: { by: string; dir: string }[]; limit?: number;
};
export const reports = {
  datasets: () => call<any[]>("/portfolio/api/reports/datasets", "GET"),
  run: (def: ReportDefinition, actor: string) =>
    call<ReportResult>("/portfolio/api/reports/run", "POST", def, actor),
  runSaved: (key: string, actor: string) =>
    call<ReportResult>(`/portfolio/api/reports/${key}/run`, "GET", undefined, actor),
};

// ---- U5 lane e: the dashboard designer (every widget run as its reader, one request per widget) ----
export type DashboardWidget = {
  id: string; kind: "KPI" | "TABLE" | "BAR"; title: string; dataset: string;
  dimensions?: string[];
  measures: { field: string; agg: string; as: string }[];
  filters?: { field: string; op: string; value: any }[];
  sort?: { by: string; dir: string }[]; limit?: number;
  position: { row: number; col: number; width: number; height: number };
};
export type DashboardDefinition = { title: string; description?: string; widgets: DashboardWidget[] };
export type DashboardListItem = { key: string; title: string; version: number; state: "ACTIVE" | "HELD"; reason?: string; definitionSha256?: string };
/** An OWN_UNIT answer names the unit it was narrowed to: its code, and its name when the unit states one. */
export type ScopeUnit = { scopeUnit?: string; scopeUnitName?: string };
export type DashboardList = ScopeUnit & {
  readAs: string; scope: string;
  shared: { state: "READ" | "NOT_STATED"; reason?: string; items: DashboardListItem[] };
  personal: DashboardListItem[];
};
export type DashboardView = ScopeUnit & {
  key: string; version: number; title: string; description?: string; widgets: DashboardWidget[];
  source: "SHARED" | "PERSONAL"; readAs: string; scope: string | null; scopeReason?: string;
  state?: "ACTIVE" | "HELD"; reason?: string; definitionSha256?: string;
};
export type WidgetRun = ScopeUnit & {
  dashboardKey?: string | null; dashboardVersion?: number | null; widgetId: string; kind: string;
  state: "STATED" | "NOT_STATED"; reason?: string; result?: ReportResult; scope: string | null; readAs: string;
};
export const dashboards = {
  list: (actor: string) => call<DashboardList>("/portfolio/api/dashboards", "GET", undefined, actor),
  shared: (key: string, actor: string) =>
    call<DashboardView>(`/portfolio/api/dashboards/shared/${encodeURIComponent(key)}`, "GET", undefined, actor),
  sharedWidget: (key: string, widgetId: string, version: number, actor: string) =>
    call<WidgetRun>(`/portfolio/api/dashboards/shared/${encodeURIComponent(key)}/widgets/${encodeURIComponent(widgetId)}?version=${version}`, "GET", undefined, actor),
  personal: (actor: string) => call<DashboardListItem[]>("/portfolio/api/dashboards/personal", "GET", undefined, actor),
  personalOne: (key: string, actor: string) =>
    call<DashboardView>(`/portfolio/api/dashboards/personal/${encodeURIComponent(key)}`, "GET", undefined, actor),
  // A delete and a fresh save restart a personal dashboard at version 1, so the definition's sha256 rides with the
  // version: a replaced dashboard is refused (DASHBOARD_DEFINITION_MOVED / PERSONAL_DASHBOARD_MOVED), never run.
  personalWidget: (key: string, widgetId: string, version: number, sha: string | undefined, actor: string) =>
    call<WidgetRun>(`/portfolio/api/dashboards/personal/${encodeURIComponent(key)}/widgets/${encodeURIComponent(widgetId)}?version=${version}${sha ? `&sha=${encodeURIComponent(sha)}` : ""}`, "GET", undefined, actor),
  savePersonal: (key: string, definition: DashboardDefinition, base: { version: number; sha?: string } | undefined, actor: string) =>
    call<DashboardListItem>(`/portfolio/api/dashboards/personal/${encodeURIComponent(key)}`, "PUT",
      base === undefined ? { definition } : base.sha ? { definition, baseVersion: base.version, baseSha256: base.sha } : { definition, baseVersion: base.version }, actor),
  deletePersonal: (key: string, version: number, sha: string | undefined, actor: string) =>
    call<{ key: string; deleted: boolean }>(`/portfolio/api/dashboards/personal/${encodeURIComponent(key)}?version=${version}${sha ? `&sha=${encodeURIComponent(sha)}` : ""}`, "DELETE", undefined, actor),
  preview: (widget: DashboardWidget, actor: string) =>
    call<WidgetRun>("/portfolio/api/dashboards/widgets/preview", "POST", { widget }, actor),
  validate: (recordKey: string | undefined, payload: DashboardDefinition, actor: string) =>
    call<{ valid: boolean; widgets: number }>("/portfolio/api/dashboards/definitions/validate", "POST",
      recordKey ? { recordKey, payload } : { payload }, actor),
};

// ---- [C1b] appended: deterministic rating-transition matrix (bespoke report, not the ad-hoc
// builder — the generic engine has no pivot, no ladder ordering and no row-normalised measure).
// Semantics: ORIGINATION -> CURRENT over booked exposures; NOT period-over-period.
export type TransitionCell = {
  fromGrade: string; toGrade: string; notches: number; count: number;
  exposure: number; rate: number; exposureRate: number;
};
export type TransitionRow = {
  fromGrade: string; cells: TransitionCell[]; totalCount: number; totalExposure: number;
  upgradedCount: number; stableCount: number; downgradedCount: number; stableRate: number;
};
export type TransitionGradeTotal = { grade: string; count: number; exposure: number };
export type TransitionExcluded = { reason: string; label: string; count: number; exposure: number | null };
export type RatingTransitionMatrix = {
  /**
   * ORIGINATION_TO_CURRENT (booked exposure rows, undated) or PERIOD_OVER_PERIOD (risk-service's
   * append-only rating history over a dated window). The two have DIFFERENT populations and
   * different exposure figures — always read `basis` before quoting a cell, and never compare the
   * two grids cell for cell. `windowOpen`/`windowClose` are the RESOLVED inclusive bounds actually
   * applied (ISO-8601 instants), set only on the period basis.
   */
  basis: string; basisLabel: string; population: string; note: string;
  jurisdiction: string | null; segment: string | null;
  windowOpen: string | null; windowClose: string | null;
  grades: string[]; rows: TransitionRow[]; columnTotals: TransitionGradeTotal[];
  scannedCount: number; scannedExposure: number | null;
  totalCount: number; totalExposure: number; stableShare: number;
  notchSummary: {
    upgradedCount: number; stableCount: number; downgradedCount: number;
    upgradedExposure: number; stableExposure: number; downgradedExposure: number;
    upgradeRate: number; stableRate: number; downgradeRate: number;
    averageNotchMovement: number; maxDowngradeNotches: number; maxUpgradeNotches: number;
  };
  notableMigrations: TransitionCell[];
  excluded: TransitionExcluded[]; excludedCount: number; excludedExposure: number | null;
  deterministic: boolean; computedAt: string;
  /**
   * ORIGINATION_TO_CURRENT: every amount is in `currency` (the book reporting currency, each EAD converted at
   * governed FX); an exposure with no rate sits in the NO_GOVERNED_FX_RATE excluded bucket, whose exposure is
   * null, and scanned / excluded exposure are then null (FX_UNAVAILABLE). PERIOD_OVER_PERIOD: `currency` null,
   * `currencyBasis` CURRENCY_NOT_CARRIED (the history names no currency). Absent on a legacy service.
   */
  currency?: string | null; currencyBasis?: BookCurrencyBasis | "CURRENCY_NOT_CARRIED" | null;
  exposureByCurrency?: ByCurrency | null; fxSnapshot?: BookFxEvidence | null; warnings?: string[] | null;
};
export const ratingTransitions = {
  // A named actor is REQUIRED (the run is stamped into the audit trail) and must hold a
  // report-run role — same governance as reports.run.
  matrix: (actor: string, q?: { jurisdiction?: string; segment?: string }) => {
    const p = new URLSearchParams();
    if (q?.jurisdiction) p.set("jurisdiction", q.jurisdiction);
    if (q?.segment) p.set("segment", q.segment);
    const qs = p.toString();
    return call<RatingTransitionMatrix>(
      "/portfolio/api/rating-transitions" + (qs ? `?${qs}` : ""), "GET", undefined, actor);
  },
  /**
   * The GENUINE period-over-period migration matrix, over risk-service's append-only rating
   * history. A separate route because it is a separate basis: a different population (the rated
   * book, not the booked exposure book) and a different exposure figure. `from`/`to` are both
   * required and inclusive — a yyyy-MM-dd date (widened to that whole UTC day) or a full ISO-8601
   * instant for a sub-day boundary. The response echoes the bounds it applied.
   */
  period: (actor: string, from: string, to: string, q?: { jurisdiction?: string; segment?: string }) => {
    const p = new URLSearchParams({ fromDate: from, toDate: to });
    if (q?.jurisdiction) p.set("jurisdiction", q.jurisdiction);
    if (q?.segment) p.set("segment", q.segment);
    return call<RatingTransitionMatrix>(
      `/portfolio/api/rating-transitions/period?${p.toString()}`, "GET", undefined, actor);
  },
};
// ---- [C1b] end

// ---- financial projections (multi-year proforma; deterministic, advisory) ----
export const projections = {
  view: (ref: string) => call<any>(`/risk/api/risk/${ref}/projection`, "GET"),
  setDrivers: (ref: string, drivers: Record<string, number>, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/projection/drivers`, "POST", { drivers }, actor),
  sensitivity: (ref: string, driver: string, delta: number, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/projection/sensitivity`, "POST", { driver, delta }, actor),
  confirm: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/projection/confirm`, "POST", undefined, actor),
  // ---- [UI foundation] projection depth + version chain (ProjectionController) ----
  /** The append-only version chain, oldest first. */
  versions: (ref: string) => call<any>(`/risk/api/risk/${ref}/projection/versions`, "GET"),
  /** Capture the current projection as the next version. Superseding a CONFIRMED one needs a
   *  reason (409 without) and a human other than its confirmer (403). */
  captureVersion: (ref: string, reason: string | undefined, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/projection/versions`, "POST", { reason }, actor),
  /** LIKELY / BEST / WORST; 409 when no scenario set is configured (never a defaulted downside). */
  scenarios: (ref: string) => call<any>(`/risk/api/risk/${ref}/projection/scenarios`, "GET"),
  /** Rolling TTM; refusals are named buckets (INCOMPLETE_WINDOW / MIXED_CURRENCY / …). */
  ttm: (ref: string) => call<any>(`/risk/api/risk/${ref}/projection/ttm`, "GET"),
  /** Group consolidation (UN_ELIMINATED_AGGREGATION); 409 no financials, 502 upstream unreadable. */
  consolidated: (ref: string) => call<any>(`/risk/api/risk/${ref}/projection/consolidated`, "GET"),
  /** Monte Carlo DSCR distribution (capability monte-carlo-projection). */
  simulate: (ref: string, iterations: number | undefined, actor: string) =>
    call<any>(`/risk/api/risk/${ref}/projection/simulate${iterations ? `?iterations=${iterations}` : ""}`,
      "POST", undefined, actor),
};

// ---- facility assessments (Theme B1–B3, risk-service AssessmentController) ----
export const assessments = {
  /** The version chain, oldest first. */
  history: (ref: string) => call<any[]>(`/risk/api/assessments/${encodeURIComponent(ref)}`, "GET"),
  /** The active pack's method per facility and why, each method's parameters, and why a run would be refused now. */
  preview: (ref: string) => call<any>(`/risk/api/assessments/${encodeURIComponent(ref)}/preview`, "GET"),
  /** The assessment of record (the latest CONFIRMED version); 404 when none is confirmed. */
  ofRecord: (ref: string) => call<any>(`/risk/api/assessments/${encodeURIComponent(ref)}/of-record`, "GET"),
  /** Run the engine: the active ASSESSMENT_METHOD pack, or with rerunOf the pack that version was pinned to.
   *  409 SIMULATED_SPREAD / SPREAD_NOT_CONFIRMED / PROJECTIONS_REQUIRED / ASSESSMENT_CURRENCY_MISMATCH. */
  run: (ref: string, body: { facilities?: Record<string, Record<string, unknown>>; rerunOf?: number; note?: string }, actor: string) =>
    call<any>(`/risk/api/assessments/${encodeURIComponent(ref)}/run`, "POST", body, actor),
  /** Confirm the latest DRAFT as the assessment of record — a person holding assessment-confirm, not its runner. */
  confirm: (ref: string, versionNo: number, actor: string) =>
    call<any>(`/risk/api/assessments/${encodeURIComponent(ref)}/versions/${versionNo}/confirm`, "POST", undefined, actor),
};

// ---- code values (the generic dropdown source of truth) ----
export type CodeValue ={ code: string; label: string; score?: number; sortOrder?: number; isDefault?: boolean };
export type CodeValueSet = { domain: string; label: string; values: CodeValue[] };
export const codeValues = {
  get: (domain: string, jurisdiction?: string) => call<CodeValueSet>(`/config/api/code-values/${domain}${jurisdiction ? `?jurisdiction=${encodeURIComponent(jurisdiction)}` : ""}`, "GET"),
  all: () => call<CodeValueSet[]>("/config/api/code-values", "GET"),
};

// ---- audit (any service exposes /api/audit) ----
// The recent-window endpoint now accepts optional server-side filters. `actor` matches on the
// user-name (contains); `q` is a free-text search over summary / subjectId / actor (so a
// counterparty NAME — which appears in the summary — filters here); the rest narrow by
// eventType / actorType / subject / date window / row cap. Blank params are omitted so a bare
// `audit.recent(svc)` stays byte-identical to before.
export type AuditQuery = {
  actor?: string;
  q?: string;
  eventType?: string;
  actorType?: string;
  subjectType?: string;
  subjectId?: string;
  from?: string;   // ISO date yyyy-MM-dd
  to?: string;     // ISO date yyyy-MM-dd
  limit?: number;
};
export const audit = {
  recent: (svc: string, query?: AuditQuery) => {
    const p = new URLSearchParams();
    if (query) {
      if (query.actor?.trim()) p.set("actor", query.actor.trim());
      if (query.q?.trim()) p.set("q", query.q.trim());
      if (query.eventType?.trim()) p.set("eventType", query.eventType.trim());
      if (query.actorType?.trim()) p.set("actorType", query.actorType.trim());
      if (query.subjectType?.trim()) p.set("subjectType", query.subjectType.trim());
      if (query.subjectId?.trim()) p.set("subjectId", query.subjectId.trim());
      if (query.from?.trim()) p.set("from", query.from.trim());
      if (query.to?.trim()) p.set("to", query.to.trim());
      if (query.limit != null) p.set("limit", String(query.limit));
    }
    const qs = p.toString();
    return call<any[]>(`/${svc}/api/audit${qs ? `?${qs}` : ""}`, "GET");
  },
  subject: (svc: string, type: string, id: string) =>
    call<any[]>(`/${svc}/api/audit/subject?type=${type}&id=${id}`, "GET"),
};

// ---- notifications outbox (G5-notify; any service exposes /api/notifications) ----
export const notifications = {
  list: (svc: string, q?: { status?: string; eventType?: string; subjectRef?: string }) => {
    const p = new URLSearchParams();
    if (q?.status) p.set("status", q.status);
    if (q?.eventType) p.set("eventType", q.eventType);
    if (q?.subjectRef) p.set("subjectRef", q.subjectRef);
    const qs = p.toString();
    return call<any[]>(`/${svc}/api/notifications` + (qs ? `?${qs}` : ""), "GET");
  },
  get: (svc: string, id: number) => call<any>(`/${svc}/api/notifications/${id}`, "GET"),
  // ---- notification-center read-state (bell + unread badge) ----
  unreadCount: (svc: string, q?: { recipient?: string; role?: string }) => {
    const p = new URLSearchParams();
    if (q?.recipient) p.set("recipient", q.recipient);
    if (q?.role) p.set("role", q.role);
    const qs = p.toString();
    return call<{ unread: number }>(`/${svc}/api/notifications/unread-count` + (qs ? `?${qs}` : ""), "GET");
  },
  markRead: (svc: string, id: number, actor: string) =>
    call<any>(`/${svc}/api/notifications/${id}/read`, "POST", undefined, actor),
  markAllRead: (svc: string, actor: string, recipient?: string) =>
    call<{ read: number }>(
      `/${svc}/api/notifications/read-all` + (recipient ? `?recipient=${encodeURIComponent(recipient)}` : ""),
      "POST", undefined, actor),
  // ---- email-actionable approve/reject (CLoM F12) ----
  // The addressed recipient records a decision from the one-time link carried in the body.
  // `token` is the sole credential (single-use); a replayed/unknown token is a 403.
  action: (svc: string, token: string, comment: string, actor: string) =>
    call<any>(`/${svc}/api/notifications/action/${encodeURIComponent(token)}`, "POST", { comment }, actor),
};

/** Currency symbol per ISO code; falls back to the code itself for anything unmapped. */
const CCY_SYMBOL: Record<string, string> = { INR: "₹", AED: "AED ", USD: "$", EUR: "€", GBP: "£" };

export const fmt = {
  /**
   * Compact, currency-aware money. Large figures are scaled to readable units so a
   * book of ₹2.6 lakh-crore no longer prints as a wall of digits: INR uses the
   * Indian scale (Cr = crore = 1e7, L = lakh = 1e5); every other currency uses the
   * international scale (Bn/Mn/K). Pass the deal/exposure currency as `ccy`.
   * Use `moneyFull` when the exact rupee figure matters (tooltips, exports).
   */
  money: (v: number, ccy = "INR") => {
    if (v == null || Number.isNaN(v)) return "—";
    const sign = v < 0 ? "-" : "";
    const abs = Math.abs(v);
    const sym = CCY_SYMBOL[ccy] ?? (ccy ? ccy + " " : "");
    const scaled = (n: number, dp: number, locale: string) =>
      sign + sym + n.toLocaleString(locale, { minimumFractionDigits: 0, maximumFractionDigits: dp });
    if (ccy === "INR") {
      if (abs >= 1e7) return scaled(abs / 1e7, 2, "en-IN") + " Cr";
      if (abs >= 1e5) return scaled(abs / 1e5, 2, "en-IN") + " L";
      return scaled(abs, 0, "en-IN");
    }
    if (abs >= 1e9) return scaled(abs / 1e9, 2, "en-US") + " Bn";
    if (abs >= 1e6) return scaled(abs / 1e6, 2, "en-US") + " Mn";
    if (abs >= 1e3) return scaled(abs / 1e3, 1, "en-US") + " K";
    return scaled(abs, 0, "en-US");
  },
  /** Exact grouped figure with the currency code — no unit scaling. */
  moneyFull: (v: number, ccy = "INR") =>
    v == null ? "—" : new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 }).format(v) + (ccy ? " " + ccy : ""),
  pct: (v: number, dp = 2) => (v == null ? "—" : (v * 100).toFixed(dp) + "%"),
  num: (v: number, dp = 2) => (v == null ? "—" : v.toFixed(dp)),
  /**
   * A rating override's notch movement, rendered with an EXPLICIT direction.
   *
   * Reads `overrideNotchMovement` — the corrected figure: the ladder distance from the grade of
   * record IMMEDIATELY BEFORE the override to the grade it set, in the canonical cross-service
   * convention (positive = DOWNGRADE, matching risk-service MasterScale.downgradeNotches and
   * portfolio-service GradeLadder).
   *
   * The legacy `overrideNotches` is deliberately NOT used as a direction: it is signed the other
   * way round (positive = UPGRADE) and measured against the never-updated model grade, so on a
   * second override it is not the movement at all. It survives here only as an UNDIRECTED
   * magnitude, for a rating row written before the corrected field existed.
   */
  notchMovement: (rating: { overrideNotchMovement?: number; overrideNotches?: number } | null | undefined) => {
    const m = rating?.overrideNotchMovement;
    if (typeof m === "number" && Number.isFinite(m)) {
      if (m === 0) return "0 notch";
      return `${m > 0 ? "↓" : "↑"}${Math.abs(m)} notch`;
    }
    const legacy = rating?.overrideNotches;
    return typeof legacy === "number" && Number.isFinite(legacy)
      ? `${Math.abs(legacy)} notch`   // magnitude only — the legacy sign is not a direction
      : "—";
  },
  /** Date-only, unambiguous "12 Mar 2026" (locale-stable; accepts ISO strings/epoch/Date). */
  date: (v: string | number | Date | null | undefined) => {
    if (v == null || v === "") return "—";
    // Parse a bare YYYY-MM-DD as LOCAL midnight, not UTC — otherwise new Date("2026-03-15")
    // is UTC and renders as the 14th in any negative-offset timezone.
    let d: Date;
    if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v)) {
      const [y, m, day] = v.split("-").map(Number);
      d = new Date(y, m - 1, day);
    } else {
      d = new Date(v);
    }
    if (isNaN(d.getTime())) return String(v);
    return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  },
  /** Date + 24h time "12 Mar 2026, 14:05" for timestamps (audit rows, events). */
  dateTime: (v: string | number | Date | null | undefined) => {
    if (v == null || v === "") return "—";
    const d = new Date(v);
    if (isNaN(d.getTime())) return String(v);
    return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) +
      ", " + d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  },
};

// ---- IP notes (In-Principle sponsorship notes; precede a full application) ----
export const ipNotes = {
  list: (params?: { counterpartyRef?: string; status?: string }) => {
    const q = new URLSearchParams();
    if (params?.counterpartyRef) q.set("counterpartyRef", params.counterpartyRef);
    if (params?.status) q.set("status", params.status);
    const qs = q.toString();
    return call<any[]>(`/origination/api/ip-notes${qs ? `?${qs}` : ""}`, "GET");
  },
  get: (ref: string) => call<any>(`/origination/api/ip-notes/${ref}`, "GET"),
  create: (body: any, actor: string) => call<any>("/origination/api/ip-notes", "POST", body, actor),
  submit: (ref: string, actor: string) =>
    call<any>(`/origination/api/ip-notes/${ref}/submit`, "POST", undefined, actor),
  approve: (ref: string, note: string | undefined, actor: string) =>
    call<any>(`/origination/api/ip-notes/${ref}/approve`, "POST", { note }, actor),
  reject: (ref: string, reason: string, actor: string) =>
    call<any>(`/origination/api/ip-notes/${ref}/reject`, "POST", { reason }, actor),
  withdraw: (ref: string, actor: string) =>
    call<any>(`/origination/api/ip-notes/${ref}/withdraw`, "POST", undefined, actor),
  convert: (ref: string, actor: string) =>
    call<any>(`/origination/api/ip-notes/${ref}/convert`, "POST", undefined, actor),
};

// ---- Account Statement Review (Banking ASR) — deterministic conduct metrics + advisory summary ----
export const bankingAsr = {
  list: (applicationRef?: string) =>
    call<any[]>(`/origination/api/banking-asr${applicationRef ? `?applicationRef=${encodeURIComponent(applicationRef)}` : ""}`, "GET"),
  get: (asrRef: string) => call<any>(`/origination/api/banking-asr/${asrRef}`, "GET"),
  create: (body: any, actor: string) => call<any>("/origination/api/banking-asr", "POST", body, actor),
  summary: (asrRef: string, actor: string) =>
    call<any>(`/origination/api/banking-asr/${asrRef}/summary`, "POST", undefined, actor),
  confirm: (asrRef: string, note: string | undefined, actor: string) =>
    call<any>(`/origination/api/banking-asr/${asrRef}/confirm`, "POST", { note }, actor),
};

// ---- TAT / MIS reporting over the case & query operational data (deterministic, read-only) ----
export const tatMis = {
  // Cycle-time / SLA / rework / throughput aggregations over WorkItem + WorkItemEvent.
  mis: (q?: { queueKey?: string; taskType?: string; from?: string; to?: string }) => {
    const p = new URLSearchParams();
    if (q?.queueKey) p.set("queueKey", q.queueKey);
    if (q?.taskType) p.set("taskType", q.taskType);
    if (q?.from) p.set("from", q.from);
    if (q?.to) p.set("to", q.to);
    const qs = p.toString();
    return call<any>("/workflow/api/tasks/mis" + (qs ? `?${qs}` : ""), "GET");
  },
  // Per-subject TAT (derived from the event timeline).
  tat: (subjectRef: string) =>
    call<any>(`/workflow/api/tasks/tat?subjectRef=${encodeURIComponent(subjectRef)}`, "GET"),
  // Query / RFI SLA rollup for a given service (auto-exposed per service by helix-common).
  querySla: (svc: string) => call<any>(`/${svc}/api/queries/sla-rollup`, "GET"),
};

// ---- case-management tasks (WorkItem inbox + queue + delegation/casework) ----
// The WorkItem case layer: round-robin / least-loaded pools, OOO delegation, claim
// (pull-from-queue), reassign, send-back (rework), complete, withdraw, and the
// append-only per-task event timeline (the TAT record). Every write forwards `actor`
// as the X-Actor hint (a login token still wins server-side); the server enforces the
// pool membership / supervisor SoD gates and surfaces a 403 the caller can toast.
export const tasks = {
  // scope: undefined/"self" -> own inbox (byte-identical to pre-U9). "team" folds in the
  // caller's subordinates (USER_HIERARCHY); pass `actor` so the X-Actor is the supervisor.
  inbox: (assignee: string, scope?: "self" | "team", actor?: string) =>
    call<any[]>(
      `/workflow/api/tasks/inbox?assignee=${encodeURIComponent(assignee)}${scope ? `&scope=${scope}` : ""}`,
      "GET", undefined, actor),
  // Open (unclaimed) tasks sitting in a queue. Reading requires pool membership or
  // supervision (403 otherwise), so pass the acting identity.
  queue: (key: string, actor?: string) =>
    call<any[]>(`/workflow/api/tasks/queue/${encodeURIComponent(key)}`, "GET", undefined, actor),
  subject: (ref: string, type?: string) =>
    call<any[]>(`/workflow/api/tasks/subject?ref=${encodeURIComponent(ref)}${type ? `&type=${encodeURIComponent(type)}` : ""}`, "GET"),
  get: (ref: string) => call<any>(`/workflow/api/tasks/${ref}`, "GET"),
  // Append-only event timeline for a task — the TAT / history record (round-robin
  // auto-assign, OOO-delegate routing, claim, reassign, send-back, complete all show here).
  timeline: (ref: string) => call<any[]>(`/workflow/api/tasks/${ref}/timeline`, "GET"),
  // Per-subject TAT rollup across every task on a subject.
  tat: (subjectRef: string) =>
    call<any>(`/workflow/api/tasks/tat?subjectRef=${encodeURIComponent(subjectRef)}`, "GET"),
  // Pull an OPEN task from the queue onto yourself.
  claim: (ref: string, actor: string) =>
    call<any>(`/workflow/api/tasks/${ref}/claim`, "POST", undefined, actor),
  // Supervisor reassign — a reason is mandatory server-side. A blank assignee returns
  // the task to the queue (OPEN).
  assign: (ref: string, assignee: string, reason: string, actor: string) =>
    call<any>(`/workflow/api/tasks/${ref}/assign`, "POST", { assignee, reason }, actor),
  complete: (ref: string, note: string | undefined, actor: string) =>
    call<any>(`/workflow/api/tasks/${ref}/complete`, "POST", { note }, actor),
  // Send back for rework — opens a fresh rework task (reworkCycle+1) to the originator.
  sendBack: (ref: string, note: string | undefined, actor: string) =>
    call<any>(`/workflow/api/tasks/${ref}/send-back`, "POST", { note }, actor),
  withdraw: (ref: string, note: string | undefined, actor: string) =>
    call<any>(`/workflow/api/tasks/${ref}/withdraw`, "POST", { note }, actor),
};

// ---- query / RFI collaboration (helix-common surface on every service) ----
// The inbox for a role dashboard reads the decision-service shared surface (the
// primary collaboration lane); `svc` overridable for other services if needed.
export const queries = {
  // Pass `actor` so the server-side, caller-scoped listing (Fix 2) reflects the signed-in
  // user (a token, when present, still wins at the gateway). subjectRef/addressee narrow
  // WITHIN the caller's visible set; they never widen it.
  list: (q?: { subjectRef?: string; addressee?: string }, svc = "decision", actor?: string) => {
    const p = new URLSearchParams();
    if (q?.subjectRef) p.set("subjectRef", q.subjectRef);
    if (q?.addressee) p.set("addressee", q.addressee);
    const qs = p.toString();
    return call<any[]>(`/${svc}/api/queries` + (qs ? `?${qs}` : ""), "GET", undefined, actor);
  },
  get: (ref: string, svc = "decision", actor?: string) =>
    call<any>(`/${svc}/api/queries/${ref}`, "GET", undefined, actor),
};

// ---- print / PDF rendering (dependency-free print pipeline) ----
// The backend returns a self-contained, print-optimised standalone HTML document
// (letterhead, governance header, embedded @media print CSS, page-break styling) whose
// body reproduces the AUTHORITATIVE artifact verbatim. The frontend opens it in a new
// window and invokes the browser's print-to-PDF ("Save as PDF"). These endpoints return
// text/html (not JSON), so they use a raw text fetch that still forwards the auth token
// and X-Actor (persisted as a *_RENDERED audit event server-side).
async function fetchText(path: string, actor = ""): Promise<string> {
  const headers: Record<string, string> = {};
  // No identity → send NO X-Actor (never fabricate a default principal), consistent with call()/postForm().
  if (actor) headers["X-Actor"] = actor;
  { const t = currentToken(); if (t) headers["Authorization"] = "Bearer " + t; }
  const res = await fetch(GATEWAY + path, { method: "GET", headers });
  const text = await res.text();
  // The error body is the ApiError JSON (or a proxy's HTML) — its message, with the status attached so
  // a caller can tell "no proposal yet" (404) from a refusal (403); never the body itself.
  if (!res.ok) fail(res.status, errorMessageFrom(res.status, res.statusText, text) || "Print render failed");
  return text;
}

export const printing = {
  // Standalone print/PDF HTML for a generated document (facility/sanction letter, …).
  documentHtml: (id: number, actor: string) =>
    fetchText(`/decision/api/docs/${id}/print`, actor),
  // Standalone print/PDF HTML for the latest credit proposal on an application.
  proposalHtml: (ref: string, actor: string) =>
    fetchText(`/decision/api/decisions/${encodeURIComponent(ref)}/credit-proposal/print`, actor),
  // Open a loaded standalone-HTML string in a new tab; the page auto-invokes the
  // browser print dialog so the user can "Save as PDF".
  //
  // Security: the HTML is served from a Blob URL opened with "noopener,noreferrer", so the new tab is
  // created with NO opener relationship at all: no `window.opener` handle back to this app (no
  // reverse-tabnabbing) and, just as important, NO copy of this tab's sessionStorage. A tab opened WITH
  // an opener starts with a copy of the opener's sessionStorage, which holds the bearer (session.ts
  // TOKEN_KEY, SEC-05: a new tab signs in by itself) — cutting `opener` after the open is too late, the
  // copy is already made. The tab IS, however, same-origin with us — a blob URL inherits the origin of
  // the page that created it — so a script in it could read this app's shared storage. Two layers keep
  // that from happening: every producer HTML-escapes the values it weaves in (server DocGen / credit
  // proposal, client company-rating print, table-export), and every print page carries a
  // Content-Security-Policy that runs only its own nonce'd auto-print script. Never open HTML here that
  // lacks that policy.
  //
  // With "noopener" window.open returns null whether or not the tab opened, so null is NOT read as
  // "pop-ups blocked" (that read toasted a false refusal on every print and revoked the URL before the
  // tab could load it). A blocked pop-up is reported by the browser's own indicator. The object URL is
  // revoked after a delay long enough for the tab to load it; only an open that throws is reported.
  openHtmlWindow: (html: string, notify?: (m: string, err?: boolean) => void): void => {
    const blobUrl = URL.createObjectURL(new Blob([html], { type: "text/html" }));
    try {
      window.open(blobUrl, "_blank", "noopener,noreferrer");
    } catch (e: any) {
      URL.revokeObjectURL(blobUrl);
      notify?.(`The print page could not be opened: ${e?.message ?? "the browser refused to open a new tab"}`, true);
      return;
    }
    setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
  },
  // Convenience: fetch + open in one call, surfacing errors through `notify`.
  print: async (
    loader: Promise<string>,
    notify?: (m: string, err?: boolean) => void,
  ): Promise<void> => {
    try {
      const html = await loader;
      printing.openHtmlWindow(html, notify);
    } catch (e: any) {
      notify?.(e?.message ?? "Print render failed", true);
    }
  },

  // ---- Word / Excel / CSV office output (same print endpoints, ?format=) ----
  // The office formats are served as an attachment (Content-Disposition), so we fetch the
  // body as a Blob and trigger a browser download using the server-supplied filename. The
  // request forwards the auth token + X-Actor (persisted as a DOCUMENT_RENDERED audit event);
  // the source artifact is never mutated by a render.
  downloadFile: async (
    path: string,
    actor: string,
    notify?: (m: string, err?: boolean) => void,
  ): Promise<void> => {
    try {
      const headers: Record<string, string> = { "X-Actor": actor };
      { const t = currentToken(); if (t) headers["Authorization"] = "Bearer " + t; }
      const res = await fetch(GATEWAY + path, { method: "GET", headers });
      if (!res.ok) fail(res.status, errorMessageFrom(res.status, res.statusText, await res.text()) || "Download failed");
      const blob = await res.blob();
      const cd = res.headers.get("Content-Disposition") || "";
      const m = /filename="?([^"]+)"?/.exec(cd);
      const filename = m ? m[1] : "helix-download";
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (e: any) {
      notify?.(e?.message ?? "Download failed", true);
    }
  },
  // Download a generated document as Word (.rtf) / Excel (.xls SpreadsheetML) / CSV.
  downloadDocument: (
    id: number,
    format: "rtf" | "xlsx" | "csv",
    actor: string,
    notify?: (m: string, err?: boolean) => void,
  ) => printing.downloadFile(`/decision/api/docs/${id}/print?format=${format}`, actor, notify),
  // Download the latest credit proposal as Word (.rtf) / Excel (.xls SpreadsheetML) / CSV.
  downloadProposal: (
    ref: string,
    format: "rtf" | "xlsx" | "csv",
    actor: string,
    notify?: (m: string, err?: boolean) => void,
  ) => printing.downloadFile(
    `/decision/api/decisions/${encodeURIComponent(ref)}/credit-proposal/print?format=${format}`,
    actor, notify),
};

// ---- [R9-G] pre-populated document versions · DMS version chain · per-stage e-mail templates ----
// Additive: the existing `docs` client (generate / clause surgery / confirm) is untouched. These
// endpoints add the ordered, append-only version chain over the SAME generated documents, plus the
// stage↔EMAIL_TEMPLATE binding surface. Figures returned here are DETERMINISTIC — each version
// carries a field ledger reconciling every substituted value to its source of record.
export type DocVersionFieldLedger = Record<string, unknown>;

export type DocVersion = {
  id: number;
  chainRef: string;
  applicationReference: string;
  templateKey: string;
  version: number;
  title: string;
  format: string;
  html: string;
  contentSha256: string;
  sizeBytes: number;
  storedDocumentId?: number | null;
  sourceDocumentId?: number | null;
  sourceStatus: string;
  clauseOrder?: string[];
  variables?: Record<string, unknown>;
  prepopulatedFields?: DocVersionFieldLedger;
  fieldSources?: Record<string, string>;
  changeSummary?: string;
  changedFields?: string[];
  current: boolean;
  supersededByVersion?: number | null;
  supersededAt?: string | null;
  supersededBy?: string | null;
  supersedeReason?: string | null;
  supersededLockConfirmedBy?: string | null;
  generatedBy?: string;
  generatedAt?: string;
};

export type DocVersionChain = {
  chainRef: string;
  applicationReference: string;
  templateKey: string;
  title: string;
  versionCount: number;
  currentVersion: number;
  currentVersionId?: number | null;
  currentSourceDocumentId?: number | null;
  currentSourceStatus?: string | null;
  locked: boolean;
  lockedBy?: string | null;
  lockedAt?: string | null;
  lastGeneratedAt?: string | null;
  lastGeneratedBy?: string | null;
};

export type DocVersionView = {
  version: DocVersion;
  bytesIntact: boolean;
  sha256Stored: string;
  sha256Recomputed?: string | null;
};

export type DocVersionCommit = {
  version: DocVersion;
  document: any;
  chain: DocVersionChain;
  supersededLockedVersion: boolean;
};

export type StageBindingView = {
  stage: string;
  templateKey?: string | null;
  jurisdiction?: string | null;
  bindingSource: "STAGE_BINDING" | "STAGE_KEY" | "NONE";
  subject?: string | null;
};

export type DocStageEvent = {
  id: number;
  applicationReference: string;
  stage: string;
  previousStage?: string | null;
  templateKey?: string | null;
  bindingSource: string;
  notificationId?: number | null;
  notificationStatus?: string | null;
  notificationTransport?: string | null;
  renderedSubject?: string | null;
  failureReason?: string | null;
  note?: string | null;
  vars?: Record<string, unknown>;
  actor: string;
  createdAt?: string;
};

export const docVersions = {
  /** Generate a pre-populated document and append it as the next version of its chain. */
  generate: (
    ref: string,
    body: { templateKey: string; variables?: Record<string, unknown>; supersedeReason?: string },
    actor: string,
  ) => call<DocVersionCommit>(
    `/decision/api/doc-versions/applications/${encodeURIComponent(ref)}/generate`, "POST", body, actor),
  chains: (ref: string) => call<DocVersionChain[]>(
    `/decision/api/doc-versions/applications/${encodeURIComponent(ref)}/chains`, "GET"),
  chain: (chainRef: string) => call<DocVersionChain>(
    `/decision/api/doc-versions/chains/${encodeURIComponent(chainRef)}`, "GET"),
  versions: (chainRef: string) => call<DocVersion[]>(
    `/decision/api/doc-versions/chains/${encodeURIComponent(chainRef)}/versions`, "GET"),
  version: (chainRef: string, version: number) => call<DocVersionView>(
    `/decision/api/doc-versions/chains/${encodeURIComponent(chainRef)}/versions/${version}`, "GET"),
  current: (chainRef: string) => call<DocVersionView>(
    `/decision/api/doc-versions/chains/${encodeURIComponent(chainRef)}/current`, "GET"),
  /** Download one immutable version's stored snapshot from the governed DMS. */
  download: (
    chainRef: string,
    version: number,
    actor: string,
    notify?: (m: string, err?: boolean) => void,
  ) => printing.downloadFile(
    `/decision/api/doc-versions/chains/${encodeURIComponent(chainRef)}/versions/${version}/download`,
    actor, notify),
};

export const docStages = {
  stages: () => call<string[]>("/decision/api/doc-stages/stages", "GET"),
  bindings: (jurisdiction?: string) => call<StageBindingView[]>(
    `/decision/api/doc-stages/bindings${jurisdiction ? `?jurisdiction=${encodeURIComponent(jurisdiction)}` : ""}`,
    "GET"),
  transition: (ref: string, body: { stage: string; note?: string }, actor: string) =>
    call<DocStageEvent>(
      `/decision/api/doc-stages/applications/${encodeURIComponent(ref)}/transition`, "POST", body, actor),
  history: (ref: string) => call<DocStageEvent[]>(
    `/decision/api/doc-stages/applications/${encodeURIComponent(ref)}`, "GET"),
};
// ---- [R9-G] end ----
// ---- [R9-E] saved-report runner + Formula Builder (FINANCIAL_TEMPLATE authoring) ----
// Both screens read the generic master engine, which is untyped (`masters.list` -> any[]).
// These wrappers give the screens ONE shape to read instead of `any` at every use site; they
// add no endpoint and change no payload.

/** A governed master record exactly as the generic engine returns it. */
export type MasterRecordRow<P = any> = {
  id: number; masterType: string; recordKey: string; jurisdiction?: string | null;
  version: number; status: string; maker?: string | null; checker?: string | null;
  payload: P; comment?: string | null; createdAt?: string; approvedAt?: string;
};

/**
 * A saved REPORT_DEFINITION. Its `recordKey` IS the key the engine executes
 * (`GET /portfolio/api/reports/{key}/run`), and the payload is a ReportDefinition verbatim —
 * so a saved run and the equivalent inline run go through the same deterministic engine and
 * must return the same figures.
 */
export type SavedReport = MasterRecordRow<ReportDefinition & { title?: string }>;

export const savedReports = {
  /**
   * Every ACTIVE saved definition, ordered by key. PENDING_APPROVAL drafts are deliberately
   * excluded: the runner may only execute what a checker has approved (and the engine's own
   * by-key lookup refuses a non-ACTIVE record anyway).
   */
  active: async (): Promise<SavedReport[]> => {
    const all = (await masters.list("REPORT_DEFINITION")) as SavedReport[];
    return (all || [])
      .filter((r) => r.status === "ACTIVE")
      .sort((a, b) => a.recordKey.localeCompare(b.recordKey));
  },
  /**
   * Run a saved definition BY KEY — same engine, same figures as the inline preview.
   *
   * The key is percent-encoded HERE because `reports.runSaved` interpolates it into the path
   * raw, and `MasterController` puts no character restriction on `recordKey`: a definition keyed
   * `q1/rating dist` would otherwise resolve to a different path and 404 even though the picker
   * lists it. Encoding at the call site keeps the pre-existing `reports` object untouched (this
   * unit only appends to api.ts); hardening `reports.runSaved` itself would cover any future
   * caller and is the better long-term home for it.
   */
  run: (key: string, actor: string) => reports.runSaved(encodeURIComponent(key), actor),
};

/** An extra INPUT line of a FINANCIAL_TEMPLATE (entered by the analyst, never computed). */
export type TemplateInputLine = { key: string; label: string };
/** An extra DERIVED line or RATIO of a FINANCIAL_TEMPLATE (computed from a formula). */
export type TemplateFormulaLine = { key: string; label: string; formula: string };

/**
 * A FINANCIAL_TEMPLATE payload. The index signature is load-bearing: the Formula Builder
 * edits this object in place, so every key it does not model (`extractionMap`, anything a
 * later round adds) round-trips to the server untouched.
 */
export type FinancialTemplatePayload = {
  templateKey: string;
  displayName?: string;
  selector?: { jurisdiction?: string; sector?: string; segment?: string };
  extraInputLines?: TemplateInputLine[];
  extraDerivedLines?: TemplateFormulaLine[];
  extraRatios?: TemplateFormulaLine[];
  extractionMap?: Record<string, string>;
  [key: string]: unknown;
};
export type FinancialTemplateRecord = MasterRecordRow<FinancialTemplatePayload>;

export const financialTemplates = {
  active: () => masters.list("FINANCIAL_TEMPLATE") as Promise<FinancialTemplateRecord[]>,
  /** The FINANCIAL_TEMPLATE slice of the shared maker-checker queue. */
  pending: async (): Promise<FinancialTemplateRecord[]> => {
    const all = (await masters.pending()) as FinancialTemplateRecord[];
    return (all || []).filter((r) => r.masterType === "FINANCIAL_TEMPLATE");
  },
  /** Maker-submit. config-service validates every formula before the draft is queued. */
  submit: (
    body: { recordKey: string; payload: FinancialTemplatePayload; jurisdiction?: string; comment?: string },
    actor: string,
  ) => masters.submit("FINANCIAL_TEMPLATE", body, actor) as Promise<FinancialTemplateRecord>,
  approve: (id: number, actor: string, comment?: string) => masters.approve(id, actor, comment) as Promise<FinancialTemplateRecord>,
  reject: (id: number, actor: string, comment?: string) => masters.reject(id, actor, comment) as Promise<FinancialTemplateRecord>,
};
// ---- [R9-E] end
// ---- [R9-F] Guided rating questionnaire · ETB auto-fill · rating explainability ----
// Appended as one contiguous block so a parallel unit's additions here merge trivially.

/** One answer to submit. itemIndex/itemFieldKey only for ITERATIVE questions. */
export type QuestionnaireAnswer = {
  questionKey: string;
  itemIndex?: number | null;
  itemFieldKey?: string | null;
  value: string;
};

/**
 * The guided dynamic questionnaire over the deal's resolved MODEL_DEFINITION.
 * `view` / `answerStep` / `confirm` carry NO AI gate — they are fully usable with every
 * AI capability switched off. Only `autofill` is governed (403 when `model-scoring` is
 * disabled), and its suggestions are advisory until `confirmSuggestion` is called.
 */
export const questionnaire = {
  view: (ref: string) => call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire`, "GET"),
  answerStep: (ref: string, sectionKey: string, answers: QuestionnaireAnswer[], actor: string) =>
    call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire/steps/${encodeURIComponent(sectionKey)}`,
              "POST", { answers }, actor),
  confirm: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire/confirm`, "POST", undefined, actor),
  // ---- advisory ETB auto-fill (governed) + the human gate ----
  autofill: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire/autofill`, "POST", undefined, actor),
  suggestions: (ref: string) =>
    call<any[]>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire/suggestions`, "GET"),
  confirmSuggestion: (ref: string, id: number, actor: string) =>
    call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire/suggestions/${id}/confirm`,
              "POST", undefined, actor),
  rejectSuggestion: (ref: string, id: number, reason: string, actor: string) =>
    call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire/suggestions/${id}/reject`,
              "POST", { reason }, actor),
  confirmAllSuggestions: (ref: string, ids: number[] | undefined, actor: string) =>
    call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/questionnaire/suggestions/confirm`,
              "POST", { ids: ids ?? [] }, actor),
};

/**
 * Rating explainability. `explain` is a pure read whose every figure is recomputed from
 * the rating's persisted scoreBreakdown — deterministic, never narrated. `narrative` adds
 * advisory prose on top (audit.ai; aiDrafted=false when no model is configured).
 * The reference endpoints record a risk-entity manual reference as audited data.
 */
export const ratingExplain = {
  explain: (ref: string) => call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/rating/explain`, "GET"),
  narrative: (ref: string, actor: string) =>
    call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/rating/explain/narrative`, "POST", undefined, actor),
  references: (ref: string) =>
    call<any[]>(`/risk/api/risk/${encodeURIComponent(ref)}/rating/references`, "GET"),
  referenceTypes: () => call<string[]>("/risk/api/risk/rating/references/types", "GET"),
  recordReference: (
    ref: string,
    body: {
      referenceType: string; referenceLabel?: string; referenceValue: string;
      referenceSource?: string; referenceAsOf?: string; justification: string;
    },
    actor: string,
  ) => call<any>(`/risk/api/risk/${encodeURIComponent(ref)}/rating/references`, "POST", body, actor),
  withdrawReference: (id: number, reason: string, actor: string) =>
    call<any>(`/risk/api/risk/rating/references/${id}/withdraw`, "POST", { reason }, actor),
};
// ---- [R9-F] end ----
// ---- [R9-K] source-system auto-populate · inbound DMS · news / adverse-media feed ----
// All three ride the canonical ingestion contract (Envelope → validate/map → idempotency guard)
// with PUSH (an external caller POSTs a raw vendor payload) and PULL (Helix fetches out). PULL is
// SIMULATED by default — no `helix.<feed>.base-url` configured means no external egress and a
// provenance vendor marked `simulated-…`.
//
// Governance: an ingested value is ADVISORY with per-field provenance and is NOT the authoritative
// borrower-profile value. `run` / `pullRegistry` / `pullGst` / `deriveBureau` write ZERO profile
// fields (the run echoes `profileFieldsWritten: 0`); only `acceptField` — a named human's act —
// writes one, and only for the field accepted. `reviewNews` dispositions an advisory signal and
// touches nothing else: no screening hit is created or resolved, no rating/grade/KYC state moves.
export const sourceFeeds = {
  // auto-populate the borrower profile
  run: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/autopopulate`, "POST", undefined, actor),
  pullRegistry: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/ingest/registry/pull`, "POST", undefined, actor),
  pullGst: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/ingest/gst/pull`, "POST", undefined, actor),
  deriveBureau: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/autopopulate/bureau`, "POST", undefined, actor),
  fields: (id: number, all = false) =>
    call<any[]>(`/counterparty/api/counterparties/${id}/autopopulate/fields${all ? "?all=true" : ""}`, "GET"),
  populatableFields: () =>
    call<string[]>("/counterparty/api/counterparties/autopopulate/populatable-fields", "GET"),
  acceptField: (fieldId: number, note: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/counterparties/autopopulate/fields/${fieldId}/accept`, "POST", { note }, actor),
  rejectField: (fieldId: number, note: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/counterparties/autopopulate/fields/${fieldId}/reject`, "POST", { note }, actor),
  // inbound DMS — the bytes land in the existing governed document store, with provenance
  pullDocument: (id: number, docType: string, actor: string) =>
    call<any>(
      `/counterparty/api/counterparties/${id}/ingest/document/pull?docType=${encodeURIComponent(docType)}`,
      "POST", undefined, actor),
  sourceDocuments: (id: number) =>
    call<any[]>(`/counterparty/api/counterparties/${id}/source-documents`, "GET"),
  // news / adverse media — advisory signals, never screening
  pullNews: (id: number, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/ingest/news/pull`, "POST", undefined, actor),
  news: (id: number, all = false) =>
    call<any[]>(`/counterparty/api/counterparties/${id}/news${all ? "?all=true" : ""}`, "GET"),
  reviewNews: (signalId: number, disposition: string, note: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/counterparties/news/${signalId}/review`, "POST", { disposition, note }, actor),
};
// ---- [/R9-K] ----
// ---- [R9-J] ICR country review — multi-FI tagged, simultaneous renewal ----
// A country's institutional-credit-risk review across every FI tagged to it by the FI_ICR deal
// structure tag AND its counterparty country of record, plus the ONE governed action that renews
// those lines together with a per-FI outcome. Every figure is quoted from limit-service /
// risk-service; the commentary is advisory and human-confirmed.
export const icrCountryReview = {
  countries: () => call<any[]>("/decision/api/icr/countries", "GET"),
  list: (country?: string) =>
    call<any[]>(`/decision/api/icr/reviews${country ? `?country=${encodeURIComponent(country)}` : ""}`, "GET"),
  get: (reviewRef: string) =>
    call<any>(`/decision/api/icr/reviews/${encodeURIComponent(reviewRef)}`, "GET"),
  create: (body: { country: string; jurisdiction?: string; currency?: string; asOf?: string }, actor: string) =>
    call<any>("/decision/api/icr/reviews", "POST", body, actor),
  draftCommentary: (reviewRef: string, actor: string) =>
    call<any>(`/decision/api/icr/reviews/${encodeURIComponent(reviewRef)}/commentary`, "POST", undefined, actor),
  confirmCommentary: (reviewRef: string, actor: string) =>
    call<any>(`/decision/api/icr/reviews/${encodeURIComponent(reviewRef)}/commentary/confirm`, "POST", undefined, actor),
  propose: (reviewRef: string, body: { lines: any[]; note?: string }, actor: string) =>
    call<any>(`/decision/api/icr/reviews/${encodeURIComponent(reviewRef)}/renewal/propose`, "POST", body, actor),
  decide: (reviewRef: string, note: string | undefined, actor: string) =>
    call<any>(`/decision/api/icr/reviews/${encodeURIComponent(reviewRef)}/renewal/decide`, "POST", { note }, actor),
};
// ---- [R9-J] end ----
// ---- [R9-D] appended: Company Rating report (the per-obligor rating DOCUMENT) ----
// Backed by risk-service GET /api/risk/{ref}/company-rating. Read-only ASSEMBLY: every figure is
// quoted verbatim from an authoritative row, so the grade/PD/LGD/EAD reconcile field-for-field with
// risk.rating(ref). A named actor is REQUIRED (the run is stamped into the audit trail) and must
// hold a report-run role — same governance as reports.run / ratingTransitions.matrix.
//
// Sections carry their OWN status so a degraded upstream is visible rather than rendering as absent
// data: AVAILABLE | NOT_APPLICABLE (the source is healthy but has nothing for this subject, e.g. the
// deal is not booked so there is no Customer-360) | UNAVAILABLE (the source could not be read). A
// non-AVAILABLE section's payload field is ALWAYS null — `history` included, which is null rather
// than [] when it could not be read — so `payload != null` is exactly equivalent to
// `status === "AVAILABLE"` and an outage can never be mistaken for an empty result.
export type CompanyRatingSectionStatus = "AVAILABLE" | "NOT_APPLICABLE" | "UNAVAILABLE";
export type CompanyRatingSection = {
  key: string; label: string; status: CompanyRatingSectionStatus;
  source: string; detail: string | null;
};
export type CompanyRatingObligor = {
  counterpartyRef: string | null; counterpartyName: string | null; jurisdiction: string | null;
  segment: string | null; sector: string | null; facilityType: string | null;
  requestedAmount: number; currency: string | null; tenorMonths: number;
  secured: boolean; collateralType: string | null; collateralValue: number; spreadConfirmed: boolean;
};
export type CompanyRatingGrade = {
  modelGrade: string; finalGrade: string; modelScore: number; pd: number; lgd: number; ead: number;
  gradeSource: string | null; pdSource: string | null; lgdSource: string | null;
  scorecardSource: string | null; philosophy: string | null; investmentGrade: boolean;
  ratedAt: string | null; scoringRuns: number;
};
export type CompanyRatingFactor = {
  factor: string; value: number; score: number; weight: number;
  contribution: number; recomputedContribution: number; contributionShare: number;
};
export type CompanyRatingScorecard = {
  factors: CompanyRatingFactor[]; weightTotal: number; contributionTotal: number;
  totalScore: number; contributionVariance: number; internallyConsistent: boolean;
  quantitativeSource: Record<string, any>;
};
export type CompanyRatingProvenance = {
  overridden: boolean; overrideNotches: number; reasonCode: string | null; overrideNote: string | null;
  overriddenBy: string | null; escalated: boolean; approvalRequired: boolean | null;
  requiredAuthority: string | null; approvalStatus: string; confirmed: boolean;
  confirmedBy: string | null; confirmedAt: string | null;
};
export type CompanyRatingCapital = {
  jurisdiction: string | null; exposureClass: string | null; ead: number;
  baseRiskWeight: number; appliedRiskWeight: number; rwa: number; capitalRequired: number;
  capitalRatio: number; rwaDensity: number; collateralHaircut: number;
  securedPortion: number; unsecuredPortion: number;
  capitalPack: string | null; ecraPack: string | null; computedAt: string | null;
};
export type CompanyRatingPricing = {
  recommendedRate: number; raroc: number; hurdleRaroc: number; belowHurdle: boolean;
  expectedLoss: number; capitalCharge: number; costOfFundsAmount: number; opexAmount: number;
  ead: number; computedAt: string | null;
};
export type CompanyRatingPeerMetric = {
  metric: string; label: string; p25: number; p50: number; p75: number; mean: number;
  count: number; subjectValue: number | null; subjectPercentile: number | null;
};
export type CompanyRatingPeers = {
  basis: string | null; segment: string | null; sector: string | null; cohortSize: number;
  metrics: CompanyRatingPeerMetric[]; note: string | null;
};
export type CompanyRatingMovement = {
  at: string | null; event: string; source: string; fromGrade: string | null; toGrade: string | null;
  notches: number | null; reasonCode: string | null; actor: string | null; actorType: string | null;
  pd: number | null; score: number | null; note: string | null;
};
export type CompanyRatingReport = {
  applicationReference: string; generatedAt: string; generatedBy: string;
  deterministic: boolean; aiInvolved: boolean; basis: string;
  obligor: CompanyRatingObligor | null;
  rating: CompanyRatingGrade;
  scorecard: CompanyRatingScorecard | null;
  provenance: CompanyRatingProvenance;
  capital: CompanyRatingCapital | null;
  pricing: CompanyRatingPricing | null;
  peers: CompanyRatingPeers | null;
  obligorRollup: Record<string, any> | null;
  history: CompanyRatingMovement[] | null;
  sections: CompanyRatingSection[];
};
export const companyRating = {
  get: (ref: string, actor: string) =>
    call<CompanyRatingReport>(
      `/risk/api/risk/${encodeURIComponent(ref)}/company-rating`, "GET", undefined, actor),
};
// ---- [R9-D] end
// ---- [R9-H] advanced collateral journey ---------------------------------------------------
// Obligor-level holdings (a collateral that exists outside any single deal), multi-borrower /
// multi-deal allocation under a server-enforced over-allocation cap, climate attributes
// (advisory -> human-confirmed, SoD), cash margin for derivatives with its own lien/mark
// treatment, and the ADVISORY pre/post-disbursement monitoring register + collateral 360.
//
// Nothing here moves Collateral.marketValue on an existing holding: that figure still moves only
// through origination.colRevalue -> origination.colReviewRevaluation (the human apply-gate).
export const collateralJourney = {
  // holdings
  createHolding: (body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/holdings`, "POST", body, actor),
  holdings: (counterpartyRef: string) =>
    call<any[]>(`/origination/api/collateral-journey/obligors/${encodeURIComponent(counterpartyRef)}/holdings`, "GET"),
  holding: (collateralId: number) =>
    call<any>(`/origination/api/collateral-journey/holdings/${collateralId}`, "GET"),
  deleteHolding: (collateralId: number, actor: string) =>
    call<void>(`/origination/api/collateral-journey/holdings/${collateralId}`, "DELETE", undefined, actor),
  // allocation across borrowers / deals — the cap is enforced server-side
  allocate: (collateralId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/holdings/${collateralId}/allocations`, "POST", body, actor),
  allocations: (collateralId: number) =>
    call<any[]>(`/origination/api/collateral-journey/holdings/${collateralId}/allocations`, "GET"),
  reallocate: (allocationId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/allocations/${allocationId}`, "PATCH", body, actor),
  releaseAllocation: (allocationId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/allocations/${allocationId}/release`, "POST", body, actor),
  // The haircut sets the allocation cap, so it has its own endpoint that re-checks the live
  // allocations — the descriptive PATCH refuses it on an obligor-level holding.
  changeHaircut: (collateralId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/holdings/${collateralId}/haircut`, "PATCH", body, actor),
  // Revaluations raised against ONE holding. The application-scoped listing cannot show an
  // obligor-level holding's rows, so a PENDING movement would otherwise be invisible.
  holdingRevaluations: (collateralId: number) =>
    call<any[]>(`/origination/api/collateral-journey/holdings/${collateralId}/revaluations`, "GET"),
  // climate risk: advisory capture -> confirm by a DIFFERENT named human
  captureClimate: (collateralId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/holdings/${collateralId}/climate`, "POST", body, actor),
  confirmClimate: (collateralId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/holdings/${collateralId}/climate/confirm`, "POST", body, actor),
  // insurance cover (feeds the INSURANCE_EXPIRY trigger)
  captureInsurance: (collateralId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/holdings/${collateralId}/insurance`, "POST", body, actor),
  // cash margin for derivatives
  lodgeCashMargin: (body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/cash-margins`, "POST", body, actor),
  cashMargin: (marginId: number) =>
    call<any>(`/origination/api/collateral-journey/cash-margins/${marginId}`, "GET"),
  markMargin: (marginId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/cash-margins/${marginId}/mark`, "POST", body, actor),
  deleteCashMargin: (marginId: number, actor: string) =>
    call<void>(`/origination/api/collateral-journey/cash-margins/${marginId}`, "DELETE", undefined, actor),
  markLien: (marginId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/cash-margins/${marginId}/lien`, "POST", body, actor),
  releaseLien: (marginId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/cash-margins/${marginId}/lien/release`, "POST", body, actor),
  // monitoring (advisory, SYSTEM-stamped; thresholds come from the COLLATERAL_MASTER)
  scanObligor: (counterpartyRef: string, actor: string) =>
    call<any>(`/origination/api/collateral-journey/obligors/${encodeURIComponent(counterpartyRef)}/monitoring/scan`, "POST", undefined, actor),
  scanApplication: (ref: string, actor: string) =>
    call<any>(`/origination/api/collateral-journey/applications/${encodeURIComponent(ref)}/monitoring/scan`, "POST", undefined, actor),
  scanHolding: (collateralId: number, actor: string) =>
    call<any>(`/origination/api/collateral-journey/holdings/${collateralId}/monitoring/scan`, "POST", undefined, actor),
  holdingTriggers: (collateralId: number) =>
    call<any[]>(`/origination/api/collateral-journey/holdings/${collateralId}/monitoring`, "GET"),
  obligorTriggers: (counterpartyRef: string) =>
    call<any[]>(`/origination/api/collateral-journey/obligors/${encodeURIComponent(counterpartyRef)}/monitoring`, "GET"),
  acknowledgeTrigger: (itemId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/monitoring/${itemId}/acknowledge`, "POST", body, actor),
  closeTrigger: (itemId: number, body: any, actor: string) =>
    call<any>(`/origination/api/collateral-journey/monitoring/${itemId}/close`, "POST", body, actor),
  // Drops origination's TTL-cached master listings so a freshly re-authored COLLATERAL_MASTER
  // threshold moves the trigger on the next scan rather than up to a minute later.
  refreshConfig: (actor: string) =>
    call<any>(`/origination/api/collateral-journey/config/refresh`, "POST", undefined, actor),
  // collateral 360 for one obligor
  obligor360: (counterpartyRef: string) =>
    call<any>(`/origination/api/collateral-journey/obligors/${encodeURIComponent(counterpartyRef)}/360`, "GET"),
};
// ---- end [R9-H] --------------------------------------------------------------------------

// ---- [R10-A] rating modifiers — deterministic, policy-bounded, HUMAN-confirmed ------------
// Appended as one fenced block at the END of the file so parallel units merge without conflict.
// NOT an AI surface: the notch is computed from the RATING_MODIFIER_POLICY master plus the deal's
// own captured data, and only a confirm by a DIFFERENT named human moves the grade of record.

/** One modifier row, exactly as risk-service persists it (no field is derived client-side). */
export type RatingModifierRow = {
  id: number;
  applicationReference: string;
  ratingId: number;
  kind: "PARENT_SUPPORT" | "GOVERNMENT_SUPPORT" | "GUARANTEE_SUPPORT" | "CREDIT_POLICY" | string;
  status: "PROPOSED" | "CONFIRMED" | "REJECTED" | "SUPERSEDED" | string;
  /** Canonical convention: POSITIVE = DOWNGRADE, negative = uplift (MasterScale.downgradeNotches). */
  notchAdjustment: number;
  requestedNotches: number;
  capApplied: boolean;
  direction: "UPGRADE" | "DOWNGRADE" | string;
  gradeBefore: string;
  gradeAfter: string;
  modelGradeAtPropose: string;
  pdBefore: number;
  pdAfter?: number | null;
  reasonCode?: string | null;
  note?: string | null;
  creditedParties?: string[] | null;
  policyMasterType: string;
  policyRecordKey: string;
  policyJurisdiction?: string | null;
  policyVersion: number;
  inputs?: Record<string, any> | null;
  proposedBy: string;
  proposedAt?: string | null;
  confirmedBy?: string | null;
  confirmedAt?: string | null;
  rejectedBy?: string | null;
  rejectedAt?: string | null;
  decisionNote?: string | null;
  supersededAt?: string | null;
  supersededReason?: string | null;
};

export type RatingModifierPolicyView = {
  masterType: string;
  recordKey: string;
  jurisdiction?: string | null;
  version: number;
  payload: Record<string, any>;
};

/**
 * The CONFIRMED, maker-checker'd modifier uplift a re-score or an override would WITHDRAW (or, on
 * the audit trail, has just withdrawn). `count` 0 means no CONFIRMED adjustment is at stake — the
 * field is always present, so an empty answer is never indistinguishable from a missing one, and it
 * never speaks for PROPOSED rows (those have moved nothing; a re-score refuses their confirm
 * instead). `notches` / `upliftNotches` are canonical (positive = DOWNGRADE), so withdrawn uplift
 * reads NEGATIVE — and only a negative `upliftNotches` is an actual loss.
 */
export type RatingModifierWithdrawal = {
  count: number;
  notches: number;
  upliftNotches: number;
  modifierIds: number[];
  kinds: string[];
  /** Guarantors / supporters whose credit enhancement stops counting (and becomes re-bankable). */
  parties: string[];
  /** The named humans whose sign-off the withdrawal sets aside. */
  confirmedBy: string[];
};

export type RatingModifierBoard = {
  applicationReference: string;
  jurisdiction: string;
  segment: string;
  rating: {
    ratingId: number;
    segment: string;
    modelScore: number;
    modelGrade: string;
    finalGrade: string;
    pd: number;
    lgd: number;
    ead: number;
    overridden: boolean;
    overrideNotches: number;
    confirmed: boolean;
    modifierNotches?: number | null;
  };
  policy: RatingModifierPolicyView | null;
  modifiers: RatingModifierRow[];
  /** What a re-score / override issued right now would withdraw — the warning BEFORE the loss. */
  withdrawalAtRisk: RatingModifierWithdrawal;
};

/**
 * The receipt shown to the human who just withdrew CONFIRMED rating-modifier uplift, or null when
 * nothing was withdrawn.
 *
 * Shared deliberately. There are THREE places a grade of record can be moved absolutely — the
 * re-score button, and the two override call sites (DealWorkspace's override dialog and Risk Lab's
 * override panel) — and originally only the re-score said out loud what it had just set aside. An
 * independent reviewer flagged the asymmetry: the override path is the one the policy rationale is
 * actually written about, since a CRO override is precisely where sign-off gets overruled, and it
 * was the half with no warning before and no receipt after. Three copies of this sentence would
 * have drifted, so there is one.
 */
export function withdrawalNotice(w: RatingModifierWithdrawal | undefined | null): string | null {
  if (!w?.count) return null;
  return `${w.count} CONFIRMED rating modifier(s) WITHDRAWN`
    + (w.upliftNotches ? ` (${w.upliftNotches} notch of uplift no longer applies)` : "")
    + (w.confirmedBy?.length ? `; sign-off by ${w.confirmedBy.join(", ")} set aside` : "")
    + ". The rows are retained SUPERSEDED and the withdrawal is on the audit trail.";
}

export const ratingModifiers = {
  board: (reference: string) =>
    call<RatingModifierBoard>(`/risk/api/rating-modifiers/${encodeURIComponent(reference)}`, "GET"),
  // Propose COMPUTES and persists; it moves nothing until a different human confirms.
  propose: (reference: string, body: { kind: string; reasonCode?: string; parentApplicationReference?: string; note?: string }, actor: string) =>
    call<RatingModifierRow>(`/risk/api/rating-modifiers/${encodeURIComponent(reference)}/propose`, "POST", body, actor),
  confirm: (id: number, note: string | undefined, actor: string) =>
    call<RatingModifierRow>(`/risk/api/rating-modifiers/${id}/confirm`, "POST", { note }, actor),
  reject: (id: number, note: string | undefined, actor: string) =>
    call<RatingModifierRow>(`/risk/api/rating-modifiers/${id}/reject`, "POST", { note }, actor),
  policy: (jurisdiction?: string, segment?: string) =>
    call<RatingModifierPolicyView>(
      `/risk/api/rating-modifiers/policy/resolve?jurisdiction=${encodeURIComponent(jurisdiction || "")}`
      + `&segment=${encodeURIComponent(segment || "")}`, "GET"),
  pending: () => call<RatingModifierRow[]>(`/risk/api/rating-modifiers/queue/pending`, "GET"),
};
// ---- end [R10-A] --------------------------------------------------------------------------
// ---- [R10-C] spreading depth: the downloadable financial spread ------------------------------
// The export is served as an attachment (Content-Disposition) and the gateway wants the bearer
// token, so a plain <a href> cannot fetch it — this reuses `printing.downloadFile`, the proven
// blob-download path, which forwards Authorization + X-Actor and honours the server-supplied
// filename. The CSV prints the ANALYSIS API's own figures (reported · annualised · presentation
// side by side, with both FX rates and the annualisation factor on every row); nothing is
// recomputed for the download, so the spreadsheet a committee marks up cannot disagree with the
// screen. The GET is audited server-side as SPREAD_EXPORT_GENERATED.
export const spreadExport = {
  path: (ref: string) => `/origination/api/applications/${encodeURIComponent(ref)}/spread/export`,
  download: (ref: string, actor: string, notify?: (m: string, err?: boolean) => void) =>
    printing.downloadFile(spreadExport.path(ref), actor, notify),
};
// ---- end [R10-C] -----------------------------------------------------------------------------
// ---- [R10-D] RAROC roll-ups (facility -> transaction -> CIF -> group) ---------------------
// A DETERMINISTIC surface. It QUOTES figures and never recomputes them, and it publishes THREE
// families that must not be blurred:
//   * ofRecord  — the AUTHORITATIVE aggregate (each deal's own PricingResult + CapitalResult,
//                 quoted verbatim and summed from TRANSACTION upward). Quote this one.
//   * projected — risk-service's GRANULAR per-facility detail. Deterministic, but risk-service
//                 states its sum need not equal the aggregate, so it carries authoritative=false.
//   * existing  — the booked / drawn position (exposure book + RAROC tracking + limit ledger).
// An unreadable upstream is a 502, never an empty roll-up.
export type RarocQuotedSource = {
  system: string; artifact: string; recordId: string | null;
  version: string | null; asOf: string | null;
};
export type RarocProjectedFigures = {
  nominalAmount: number; ead: number; rwa: number; expectedLoss: number; capitalCharge: number;
  raroc: number; recommendedRate: number; hurdleRaroc: number;
  rarocBasis: string; rateBasis: string;
  belowHurdleFacilities: number; facilityCount: number;
  authoritative: boolean; note: string;
};
export type RarocOfRecordFigures = {
  ead: number; rwa: number; capitalRequired: number; expectedLoss: number; capitalCharge: number;
  costOfFundsAmount: number; opexAmount: number;
  raroc: number; recommendedRate: number; hurdleRaroc: number;
  rarocBasis: string; rateBasis: string;
  belowHurdleTransactions: number; transactionCount: number;
  eadDeltaVsGranular: number; rwaDeltaVsGranular: number; rarocDeltaVsGranular: number;
  authoritative: boolean; note: string;
};
export type RarocExistingFigures = {
  sanctioned: number; utilised: number; available: number;
  utilisationCoveredFacilities: number; utilisationFacilities: number;
  bookedEad: number | null; bookedRwa: number | null; bookedCapitalRequired: number | null;
  actualRaroc: number | null; actualRarocBasis: string;
  actualRarocCoveredTransactions: number; transactionCount: number;
  /** Always LEDGER_BASE_CURRENCY_BOOKED_NODE_CURRENCY: the ledger figures (sanctioned /
   *  utilised / available) are platform BASE currency, the booked figures are the node's own
   *  currency. The block deliberately mixes the two rather than converting either. */
  currencyBasis: string;
  /** WHICH ledger balance `utilised` is — OUTSTANDING (current, revolving), CUMULATIVE_DRAWN
   *  (gross lifetime, non-revolving), MIXED (both kinds inside a parent's total) or NONE. A
   *  facility whose revolving flag the ledger did not publish is not covered at all; it sits in
   *  the LEDGER_UTILISATION_BASIS_UNKNOWN bucket. */
  utilisationBasis: string;
  granularityNote: string;
};
export type RarocVariance = {
  eadDelta: number | null; rwaDelta: number | null; capitalDelta: number | null;
  rarocDelta: number | null; utilisationRate: number;
  /** NULL where any covered facility's ledger balances are not provably in the currency its EAD
   *  is quoted in (the MIXED_CURRENCY_LEDGER bucket names them) — the roll-up withholds the ratio
   *  rather than dividing a base-currency balance by an own-currency EAD. A guarded 0 still means
   *  the ledger covers nothing beneath the node. */
  drawdownRate: number | null;
  comparable: boolean; note: string;
};
export type RarocDealQuoted = {
  grade: string | null; pd: number; lgd: number;
  ratingEad: number; capitalEad: number; capitalRwa: number; capitalRequired: number;
  exposureClass: string | null;
  pricingEad: number; expectedLoss: number; capitalCharge: number;
  costOfFundsAmount: number; opexAmount: number;
  recommendedRate: number; raroc: number; hurdleRaroc: number; belowHurdle: boolean;
  bookedEad: number; bookedRwa: number; bookedCapitalRequired: number;
  granularEadDelta: number; granularRwaDelta: number; granularRarocDelta: number;
  note: string;
};
export type RarocRollupNode = {
  level: string; nodeRef: string; label: string; parentRef: string | null;
  grade: string | null; currency: string | null;
  transactionCount: number; facilityCount: number;
  projected: RarocProjectedFigures;
  ofRecord: RarocOfRecordFigures | null;
  existing: RarocExistingFigures;
  variance: RarocVariance;
  dealQuoted: RarocDealQuoted | null;
  sources: RarocQuotedSource[]; children: RarocRollupNode[];
};
export type RarocLevelSummary = {
  level: string; nodeCount: number;
  projected: RarocProjectedFigures;
  ofRecord: RarocOfRecordFigures | null;
  existing: RarocExistingFigures;
  variance: RarocVariance;
};
export type RarocExcludedBucket = {
  reason: string; label: string; scope: string; level: string; count: number; amount: number;
};
export type RarocGradeBand = {
  grade: string; transactionCount: number;
  granularEad: number; granularCapitalCharge: number; granularRaroc: number;
  ofRecordEad: number; ofRecordCapitalCharge: number; ofRecordRaroc: number;
  ofRecordRarocBasis: string;
  bookedEad: number | null; actualRaroc: number | null;
};
export type RarocRollupView = {
  basis: string; output: string; population: string; note: string;
  authoritativeFamily: string;
  groupRef: string | null; counterpartyRef: string | null; reference: string | null;
  ladder: string[];
  levels: RarocLevelSummary[];
  tree: RarocRollupNode[];
  gradeBands: RarocGradeBand[];
  excluded: RarocExcludedBucket[]; excludedCount: number; excludedAmount: number;
  scannedTransactions: number; scannedBookedEad: number;
  rolledTransactions: number; rolledFacilities: number;
  maxTransactions: number;
  sources: RarocQuotedSource[];
  deterministic: boolean; quotedNotRecomputed: boolean; computedAt: string;
};
export const rarocRollup = {
  // A named actor is REQUIRED (the run is stamped into the append-only audit trail) and must hold
  // a report-run role — same governance as reports.run and ratingTransitions.matrix.
  view: (actor: string, q?: {
    groupRef?: string; counterpartyRef?: string; reference?: string;
    output?: "DETAILED" | "SUMMARY";
  }) => {
    const p = new URLSearchParams();
    if (q?.groupRef) p.set("groupRef", q.groupRef);
    if (q?.counterpartyRef) p.set("counterpartyRef", q.counterpartyRef);
    if (q?.reference) p.set("reference", q.reference);
    if (q?.output) p.set("output", q.output);
    const qs = p.toString();
    return call<RarocRollupView>(
      "/portfolio/api/raroc-rollup" + (qs ? `?${qs}` : ""), "GET", undefined, actor);
  },
};
// ---- [R10-D] end ---------------------------------------------------------------------------
// ---- [R10-E] appended: standalone RAROC workflow (risk-service, /api/raroc-cases).
// A RAROC case exists WITHOUT a LoanApplication — it prices a prospective transaction that has no
// deal yet. Its figures are DETERMINISTIC (the same CapitalEngine / PricingEngine / FtpService the
// deal path calls); opening, re-quoting, attaching and withdrawing are named-human transitions.
// Pricing a case never creates or moves a booked deal's PricingResult / CapitalResult.
export type RarocCaseInputs = {
  counterpartyRef?: string;
  counterpartyName?: string;
  jurisdiction?: string;
  segment?: string;
  sector?: string;
  facilityType?: string;
  requestedAmount?: number;
  currency?: string;
  tenorMonths?: number;
  collateralType?: string;
  collateralValue?: number;
  secured?: boolean;
  repaymentProfile?: string;
  moratoriumMonths?: number;
  limitReference?: string;
  limitHeadroom?: number;
  guarantorName?: string;
  guaranteeAmount?: number;
  groupReference?: string;
  groupName?: string;
  assumedGrade?: string;
  ratingSource?: "ASSUMED" | "QUOTED" | "DEAL_RATING";
  assumedDscr?: number;
  dueDiligenceDone?: boolean;
  notes?: string;
};

export type RarocCaseRow = {
  id: number;
  caseRef: string;
  /** NULL until a human attaches the case — a standalone case has no deal. */
  applicationReference: string | null;
  /** Where the inputs were copied from on the "from CP" path (provenance, not ownership). */
  seededFromReference: string | null;
  inputSource: "MANUAL" | "APPLICATION";
  status: "DRAFT" | "PRICED" | "ATTACHED" | "WITHDRAWN";
  counterpartyRef?: string | null;
  counterpartyName?: string | null;
  jurisdiction: string;
  segment: string;
  sector?: string | null;
  facilityType: string;
  requestedAmount: number;
  currency: string;
  tenorMonths: number;
  collateralType?: string | null;
  collateralValue: number;
  secured: boolean;
  repaymentProfile?: string | null;
  moratoriumMonths: number;
  limitReference?: string | null;
  limitHeadroom: number;
  guarantorName?: string | null;
  guaranteeAmount: number;
  groupReference?: string | null;
  groupName?: string | null;
  assumedGrade: string;
  ratingSource: "ASSUMED" | "QUOTED" | "DEAL_RATING";
  assumedDscr: number;
  dueDiligenceDone: boolean;
  pd: number;
  lgd: number;
  pricingEad: number;
  capitalEad: number;
  exposureClass?: string | null;
  appliedRiskWeight: number;
  rwa: number;
  capitalRequired: number;
  capitalRatio: number;
  expectedLoss: number;
  capitalCharge: number;
  costOfFundsAmount: number;
  opexAmount: number;
  recommendedRate: number;
  raroc: number;
  hurdleRaroc: number;
  belowHurdle: boolean;
  capitalTrace?: Record<string, any> | null;
  pricingBreakdown?: Record<string, any> | null;
  pricingDetail?: Record<string, any> | null;
  /** The pricer's own note. Three separate columns so no transition erases another's rationale. */
  notes?: string | null;
  attachNote?: string | null;
  withdrawReason?: string | null;
  createdBy: string;
  pricedBy?: string | null;
  attachedBy?: string | null;
  pricedAt?: string | null;
  attachedAt?: string | null;
  createdAt?: string | null;
};

export const rarocCases = {
  list: (filter?: { applicationReference?: string; seededFrom?: string }) => {
    const q = new URLSearchParams();
    if (filter?.applicationReference) q.set("applicationReference", filter.applicationReference);
    if (filter?.seededFrom) q.set("seededFrom", filter.seededFrom);
    const qs = q.toString();
    return call<RarocCaseRow[]>(`/risk/api/raroc-cases${qs ? "?" + qs : ""}`, "GET");
  },
  get: (caseRef: string) =>
    call<RarocCaseRow>(`/risk/api/raroc-cases/${encodeURIComponent(caseRef)}`, "GET"),
  /** `seedFromApplicationReference` is optional — omit it for a fully standalone case. */
  open: (body: { seedFromApplicationReference?: string; inputs?: RarocCaseInputs }, actor: string) =>
    call<RarocCaseRow>("/risk/api/raroc-cases", "POST", body, actor),
  updateInputs: (caseRef: string, inputs: RarocCaseInputs, actor: string) =>
    call<RarocCaseRow>(`/risk/api/raroc-cases/${encodeURIComponent(caseRef)}/inputs`, "PUT", { inputs }, actor),
  price: (caseRef: string, actor: string) =>
    call<RarocCaseRow>(`/risk/api/raroc-cases/${encodeURIComponent(caseRef)}/price`, "POST", undefined, actor),
  attach: (caseRef: string, body: { applicationReference: string; note?: string }, actor: string) =>
    call<RarocCaseRow>(`/risk/api/raroc-cases/${encodeURIComponent(caseRef)}/attach`, "POST", body, actor),
  withdraw: (caseRef: string, reason: string, actor: string) =>
    call<RarocCaseRow>(`/risk/api/raroc-cases/${encodeURIComponent(caseRef)}/withdraw`, "POST", { reason }, actor),
};
// ---- [R10-E] end
// ---- [R10-J] model repository + Model Builder pre-submit gates -----------------------------
// Read-only, config-service. AUTHORING itself stays on the generic master engine
// (`masters.submit` / `masters.approve`), so a scoring model goes through exactly the same
// maker-checker + SoD path as every other master; these endpoints only tell the author what the
// authoring gate and the resolver would do with what they have composed.

/** Two-tier findings from the MODEL_DEFINITION authoring gate: errors refuse, warnings inform. */
export type ModelValidationReport = { ok: boolean; errors: string[]; warnings: string[] };

/** One authored model definition as the repository presents it (selector + where it resolves). */
export type ModelRepositoryRow = {
  id: number; recordKey: string; jurisdiction?: string; version: number; status: string;
  maker?: string; checker?: string; comment?: string;
  modelKey?: string; displayName?: string; selector?: Record<string, unknown>;
  ratingModelOfRecord: boolean; sectionCount: number; parameterCount: number;
  scoredParameterCount: number; standardisedScale: boolean; externalAgency?: string;
  targets: string; resolvesFor: string; live: boolean; shadowedBy?: string;
  tiedWith: string[]; findings: string[]; notes: string[];
};

/** What the resolver does with a selector today, and what a new record on it would do. */
export type ModelSelectorPreview = {
  profile: { jurisdiction?: string; sector?: string; segment?: string };
  resolvesToday?: string; resolvesTodayVersion?: number; resolvesTodayModelKey?: string;
  // REPUBLISHES_SELF / NARROWS_OWN_COVERAGE are the self-edit verdicts: the incumbent for this
  // profile IS the record being edited, so it is neither shadowed nor a tie — the only question is
  // whether the new selector still covers everything the live version covered.
  outcome: "TIE" | "SUPERSEDES_BY_VERSION" | "FIRST_MATCH" | "WINS_MORE_SPECIFIC" | "SHADOWED"
    | "REPUBLISHES_SELF" | "NARROWS_OWN_COVERAGE";
  ambiguous: boolean; tiedWith: string[]; prospectiveVersion: number; message: string;
};

/** The governed ladders a model's scale block must be authored against. */
export type ModelScales = {
  masterScale: string[];
  agencies: { key: string; name: string; scale: string[] }[];
};

export const modelRepo = {
  list: () => call<ModelRepositoryRow[]>("/config/api/models/repository", "GET"),
  validate: (recordKey: string, payload: unknown) =>
    call<ModelValidationReport>("/config/api/models/validate", "POST", { recordKey, payload }),
  selectorPreview: (sel: {
    jurisdiction?: string; sector?: string; segment?: string;
    recordKey?: string; recordJurisdiction?: string;
  }) => {
    const q = new URLSearchParams();
    Object.entries(sel).forEach(([k, v]) => { if (v) q.set(k, v); });
    return call<ModelSelectorPreview>(`/config/api/models/selector-preview?${q.toString()}`, "GET");
  },
  scales: () => call<ModelScales>("/config/api/models/scales", "GET"),
};
// ---- end [R10-J] --------------------------------------------------------------------------

// ---- FinExtract (built-in module: financial-statement extraction) --------------------------------
// Origination pulls the module's run server-side; the browser never posts figures. A READY run is an
// advisory snapshot; adopting it (one batch, basis chosen per deal) drafts an UNCONFIRMED spread that
// a second human confirms.
export const finExtract = {
  status: () => call<{ module: string; available: boolean; primaryPath: string; message: string }>(
    "/origination/api/fin-extract/status", "GET"),
  list: (ref: string) => call<any[]>(`/origination/api/applications/${ref}/fin-extract`, "GET"),
  get: (ref: string, id: number, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/fin-extract/${id}`, "GET", undefined, actor),
  start: (ref: string, file: File, actor: string) => {
    const form = new FormData();
    form.append("file", file, file.name);
    return postForm<any>(`/origination/api/applications/${ref}/fin-extract`, form, actor);
  },
  refresh: (ref: string, id: number, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/fin-extract/${id}/refresh`, "POST", {}, actor),
  adopt: (ref: string, id: number, body: { basis: string; note?: string }, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/fin-extract/${id}/adopt`, "POST", body, actor),
  reject: (ref: string, id: number, reason: string, actor: string) =>
    call<any>(`/origination/api/applications/${ref}/fin-extract/${id}/reject`, "POST", { reason }, actor),
  // The source page as a blob URL (an <img> cannot send X-Actor). The caller revokes it.
  pageImage: async (ref: string, id: number, page: number, actor: string): Promise<string> => {
    const headers: Record<string, string> = {};
    if (actor) headers["X-Actor"] = actor;
    { const t = currentToken(); if (t) headers["Authorization"] = "Bearer " + t; }
    const res = await fetch(`${GATEWAY}/origination/api/applications/${ref}/fin-extract/${id}/pages/${page}`, { headers });
    // The module's own reason (ApiError.message) when it states one — never its raw body.
    if (!res.ok) fail(res.status, `Source page ${page} unavailable — ${errorMessageFrom(res.status, res.statusText, await res.text())}`);
    return URL.createObjectURL(await res.blob());
  },
};

// ---- [unit 3b-config] PD calibration import (Auto-scoring → governed RATING_PD_MAP draft) ----
// config-service pulls a PUBLISHED Auto-scoring revision's grade → PD calibration server-side; the
// browser never posts a PD. The import lands an INACTIVE, UNSIGNED RATING_PD_MAP draft that a
// POLICY_APPROVER and a MODEL_RISK approver must both sign (neither the importer nor the revision's
// upstream authors). Nothing on this path is AI: no model is called, and the screens use no AI chip.
export type PdCalibrationGrade = { grade: string; pd: number | null; minScore?: number | null };
export type PdCalibrationPackage = {
  modelCode: string; revisionId: string; revision: number; revisionHash: string; calibrationHash: string;
  status: string; superseded: boolean; supersededBy?: string | null; latestCalibrationHash?: string | null;
  publishesPd: boolean; grades: PdCalibrationGrade[]; entityTypes: string[];
  createdBy?: string | null; publishedBy?: string | null; publishedAt?: string | null;
};
export type PdCalibrationRevision = {
  revisionId: string; revision: number; configHash: string; createdBy?: string; createdAt?: string;
  publishedBy?: string; publishedAt?: string; superseded: boolean;
};
export type PdCalibrationStatus = {
  module: string; available: boolean; servesCalibration: boolean | null; baseUrl: string;
  primaryPath: "AUTOSCORING_IMPORT" | "HAND_AUTHORED_FALLBACK"; message: string;
  ladder: string[]; governedLadder: string[]; ladderDrift: string[];
};
export type RulePackControlReadiness = { signedBy?: string | null; eligible: boolean; reasons: string[] };
export type RulePackReadiness = {
  packId: number; code: string; type: string; jurisdiction: string; version: number; active: boolean;
  fullySignedOff: boolean; basedOnVersion: number | null; headVersion: number; stale: boolean;
  staleBasis?: "RECORDED" | "VERSION_ORDER_LEGACY" | null; staleReason?: string | null; imported: boolean;
  calibration?: any; ladder: string[]; validatorProblems: string[]; previewRequired: boolean;
  previewAckBy?: string | null; previewAckAt?: string | null; previewSha256?: string | null;
  actor?: string | null; note?: string | null;
  policy: RulePackControlReadiness; modelRisk: RulePackControlReadiness;
};
export type PdCalibrationImportBody = {
  modelCode: string; revisionId: string; gradeMap: Record<string, string>; jurisdiction: string;
  expectedRevisionHash?: string; effectiveFrom?: string; code?: string; rationale?: string;
};
export type PdCalibrationModel = {
  modelCode: string; revision: number | null; source: string; gradeCount: number; entityTypes: string[];
};
export type PdCalibrationPkg = {
  calibration: PdCalibrationPackage; ladder: string[]; jurisdictionWide: string;
  eligibility: { importable: boolean; problems: string[] };
};
export const pdCalibration = {
  status: () => call<PdCalibrationStatus>("/config/api/rulepacks/import/autoscoring/status", "GET"),
  models: (actor: string) =>
    call<PdCalibrationModel[]>("/config/api/rulepacks/import/autoscoring/models", "GET", undefined, actor),
  revisions: (model: string, actor: string) =>
    call<PdCalibrationRevision[]>(
      `/config/api/rulepacks/import/autoscoring/models/${encodeURIComponent(model)}/revisions`, "GET", undefined, actor),
  pkg: (model: string, revisionId: string, actor: string) =>
    call<PdCalibrationPkg>(
      `/config/api/rulepacks/import/autoscoring/models/${encodeURIComponent(model)}/revisions/${encodeURIComponent(revisionId)}`,
      "GET", undefined, actor),
  importDraft: (body: PdCalibrationImportBody, actor: string) =>
    call<any>("/config/api/rulepacks/import/autoscoring", "POST", body, actor),
  readiness: (id: number, actor: string) =>
    call<RulePackReadiness>(`/config/api/rulepacks/${id}/readiness`, "GET", undefined, actor),
  // risk-service's read-only Calibration Impact Preview (built by the risk half of step 3b).
  preview: (packCode: string, version: number, actor: string) =>
    call<any>(`/risk/api/risk/calibration/preview?packCode=${encodeURIComponent(packCode)}&version=${version}`,
      "GET", undefined, actor),
  previewAck: (id: number, actor: string) =>
    call<any>(`/config/api/rulepacks/${id}/preview-ack`, "POST", undefined, actor),
  pdStatus: (jurisdiction: string) =>
    call<{ jurisdiction: string; packCode: string | null; version: number | null; valid: boolean;
           problems: string[]; calibration?: any }>(
      `/config/api/rulepacks/pd-calibration/status?jurisdiction=${encodeURIComponent(jurisdiction)}`, "GET"),
  lookup: (code: string, version: number) =>
    call<any>(`/config/api/rulepacks/lookup?code=${encodeURIComponent(code)}&version=${version}`, "GET"),
};
// ---- end [unit 3b-config]

// ---- [unit 3a] Auto-scoring answers behind /model/suggest ---------------------------------------
// risk-service calls the Auto-scoring module server-to-server with the deal's own documents; the
// browser never posts a package to the module (the gateway refuses /autoscoring/api/cps/**). These
// two reads drive the Risk Lab ModelCard's status chip and its run history; the recommendations
// themselves arrive on models.render/suggest, each with its own origin, evidence and fallback reason.
export interface AutoscoringStatus {
  module: string;
  available: boolean;
  answerable: boolean;
  primaryPath: "AUTOSCORING" | "BUILT_IN_FALLBACK";
  assessmentClient: string | null;
  clientCallsAModel: boolean | null;
  message: string;
}
export const autoscoringAnswers = {
  status: () => call<AutoscoringStatus>("/risk/api/risk/autoscoring/status", "GET"),
  runs: (ref: string) => call<any[]>(`/risk/api/risk/${ref}/model/autoscoring`, "GET"),
};
// ---- end [unit 3a] ------------------------------------------------------------------------------

// ---- [unit 3b-risk] rating calibration pins + RATING_PD_MAP impact preview (read-only) ----
// Deterministic reads only: nothing here is produced by a model. The preview writes nothing.
export type CalibrationPackSide = {
  id: number; code: string; version: number; jurisdiction: string; active: boolean; fullySignedOff: boolean;
  status: string; createdBy?: string; calibrationSource: string; calibrationRef?: string | null; coverage: string;
  missingGrades: string[]; pds: Record<string, number | null>; calibration: Record<string, any>;
};
export type CalibrationGradeImpact = {
  grade: string; ratings: number; ead: number; activePd: number | null; activePdServedBy: string;
  candidatePd: number | null; pdDelta: number | null; pdDeltaBps: number | null; elOfRecord: number;
  elActive: number | null; elCandidate: number | null; elDelta: number | null; byPinnedPack: Record<string, number>;
};
export type CalibrationPreview = {
  jurisdiction: string; packType: string; packId: number; packCode: string; version: number;
  candidate: CalibrationPackSide; active: CalibrationPackSide | null; activeBasis?: string;
  perGrade: CalibrationGradeImpact[];
  totals: {
    ratings: number; ead: number; elOfRecord: number; elActive: number | null; elCandidate: number | null;
    elDelta: number | null; gradesWithPdChange: string[]; gradesNotInCandidate: string[]; amountBasis?: string;
  };
  routing: {
    tierChanges: number; tierBasis: string;
    belowHurdleIndicative: {
      computed: boolean; basis: string; pricedRatings: number; notComputable: number; newlyBelowHurdle: number;
      newlyAboveHurdle: number; deviationEscalatesOneLevel: boolean | null; indicativeRoutingChanges: number | null;
      note?: string;
    };
  };
  noRetroactiveMovement: string;
  evidence: { outcomeBasedDiscriminatoryEvidence: boolean; statement: string };
  bookAsOf: { ratingsConsidered: number; maxRatingId: number | null; excludedNoJurisdiction: number; excludedOtherJurisdiction: number };
  previewHash: string; generatedAt: string;
};
export type CalibrationCoverageRow = {
  jurisdiction: string; packId: number | null; packCode: string | null; packVersion: number | null; coverage: string;
  missingGrades: string[]; calibrationSource: string | null; calibrationRef: string | null; behaviour: string;
};
export type CalibrationStatus = {
  startup: { result: string; scannedAt: string | null; rows: CalibrationCoverageRow[]; message?: string };
  live: { result: string; scannedAt: string | null; rows: CalibrationCoverageRow[]; message?: string };
};
export const calibration = {
  preview: (q: { packId?: number; packCode?: string; version?: number }) => {
    const p = new URLSearchParams();
    if (q.packId != null) p.set("packId", String(q.packId));
    if (q.packCode) p.set("packCode", q.packCode);
    if (q.version != null) p.set("version", String(q.version));
    return call<CalibrationPreview>(`/risk/api/risk/calibration/preview?${p}`, "GET");
  },
  status: () => call<CalibrationStatus>("/risk/api/risk/calibration/status", "GET"),
  pdPackHistory: (j: string) =>
    call<any[]>(`/config/api/rulepacks/history?jurisdiction=${encodeURIComponent(j)}&type=RATING_PD_MAP`, "GET"),
};
// ---- end [unit 3b-risk] ----

// ---- [U1 lane c] projection validation (risk-service; read-only, deterministic) ----
export type ProjectionValidationLine = {
  line: string; period: string; projected: number | null; actual: number | null; variance: number | null;
  variancePct: number | null; tolerancePct: number | null; withinTolerance: boolean | null; status: string; reason: string;
};
export type ProjectionValidation = {
  reference: string; status: "EVALUATED" | "NOT_EVALUATED" | "NOT_STATED"; reason: string;
  policy: { recordKey: string; version: number } | null;
  basis: { projection: { reference: string; versionNo: number | null; confirmedBy: string | null };
           actual: { reference: string; spreadVersionNo: number | null } } | null;
  currency: string | null; lines: ProjectionValidationLine[];
};
/** A renewed deal's prior confirmed projection against its spread of record, under PROJECTION_VALIDATION_POLICY.
 *  (A standalone export: the `risk` client object lives at another lane's anchor, so it is not extended here.) */
export const riskProjectionValidation = (ref: string) =>
  call<ProjectionValidation>(`/risk/api/risk/${encodeURIComponent(ref)}/projection-validation`, "GET");
// ---- end [U1 lane c] ----

// ---- [unit 4] AI CAM memo narrative (CPS figures go in as input) ----
// decision-service calls AI CAM server-to-server with CPS's figures package as a structured input;
// figure sections are CPS's own deterministic render, AI CAM writes only the narrative, and each
// narrative section waits for a named person other than the requester (and other than its editor).
export interface AiCamStatus {
  module: string; available: boolean; primaryPath: "AICAM" | "BUILT_IN_FALLBACK";
  templateKey: string; baseUrl?: string; message: string;
}
export const aicam = {
  status: () => call<AiCamStatus>("/decision/api/aicam/status", "GET"),
  figuresPackage: (ref: string) => call<any>(`/decision/api/aicam/applications/${ref}/figures-package`, "GET"),
  listMemos: (ref: string) => call<any[]>(`/decision/api/aicam/applications/${ref}/memos`, "GET"),
  getMemo: (ref: string, id: number) => call<any>(`/decision/api/aicam/applications/${ref}/memos/${id}`, "GET"),
  requestMemo: (ref: string, body: AiCamMemoRequest, actor: string) =>
    call<any>(`/decision/api/aicam/applications/${ref}/memos`, "POST", body, actor),
  refreshMemo: (ref: string, id: number, actor: string) =>
    call<any>(`/decision/api/aicam/applications/${ref}/memos/${id}/refresh`, "POST", {}, actor),
  cancelMemo: (ref: string, id: number, actor: string) =>
    call<any>(`/decision/api/aicam/applications/${ref}/memos/${id}/cancel`, "POST", {}, actor),
  // Theme A3: an edit needs a reason (400 without one) and appends a MANUAL version; the AI draft is kept.
  editNarrative: (id: number, narrative: string, reason: string, actor: string) =>
    call<any>(`/decision/api/aicam/narratives/${id}/edit`, "POST", { narrative, reason }, actor),
  versions: (id: number) => call<any[]>(`/decision/api/aicam/narratives/${id}/versions`, "GET"),
  redline: (id: number) => call<AiCamRedline>(`/decision/api/aicam/narratives/${id}/redline`, "GET"),
  // Theme A4: a named person releases a HELD narrative over the checks it failed, with a reason.
  releaseNarrative: (id: number, reason: string, actor: string) =>
    call<any>(`/decision/api/aicam/narratives/${id}/release`, "POST", { reason }, actor),
  // Theme A2: the figures with their document / page / paragraph anchors.
  evidence: (id: number, actor: string) => call<any>(`/decision/api/aicam/narratives/${id}/evidence`, "GET", undefined, actor),
  // Theme A2: the deal's document as a blob URL (an <iframe> cannot send X-Actor). The caller revokes it.
  documentUrl: async (ref: string, memoId: number, docId: number, actor: string): Promise<string> => {
    const headers: Record<string, string> = {};
    if (actor) headers["X-Actor"] = actor;
    { const t = currentToken(); if (t) headers["Authorization"] = "Bearer " + t; }
    const res = await fetch(`${GATEWAY}/decision/api/aicam/applications/${ref}/memos/${memoId}/documents/${docId}/file`, { headers });
    if (!res.ok) fail(res.status, errorMessageFrom(res.status, res.statusText, await res.text()));
    return URL.createObjectURL(await res.blob());
  },
  // Theme A6: AI CAM's Word / PDF export (draft banner, memo and template version on it).
  exportPath: (ref: string, memoId: number, format: "docx" | "pdf") =>
    `/decision/api/aicam/applications/${ref}/memos/${memoId}/export.${format}`,
  reviewNarrative: (id: number, approve: boolean, note: string | undefined, actor: string) =>
    call<any>(`/decision/api/aicam/narratives/${id}/review`, "POST", { approve, note }, actor),
  fallbackDrafts: (ref: string, body: { sections?: string[]; hint?: string }, actor: string) =>
    call<any[]>(`/decision/api/aicam/applications/${ref}/fallback-drafts`, "POST", body, actor),
  figureCheck: (applicationReference: string, text: string) =>
    call<any>("/decision/api/aicam/figure-check", "POST", { applicationReference, text }),
  narratives: (ref: string) => call<any[]>(`/decision/api/commentary/applications/${ref}`, "GET"),
};
// ---- end [unit 4] ----

// ---- [Theme A] memo template studio, request types, redline ----
// decision-service is CPS's governed door to AI CAM's memo formats (templates, section prompts, code lists): server to
// server with the named X-Actor, never the browser to /aicam/**. A write needs a person holding memo-template-govern,
// and maker-checker (the maker / submitter never approves) is checked before the module's own.
export interface AiCamMemoRequest {
  templateKey?: string;
  requestType?: string;
  proceedWithGaps?: boolean;
  gapsReason?: string;
  sendDocuments?: boolean;
  documentIds?: number[];
}
export interface AiCamRedlineSegment { op: "EQUAL" | "INSERT" | "DELETE"; text: string; author: string | null }
export interface AiCamRedline {
  narrativeId: number; section: string; sectionName: string; status: string; versions: number; aiAuthor: string;
  segments: AiCamRedlineSegment[]; wordsKeptFromDraft: number; wordsAddedByPeople: number; wordsRemovedFromDraft: number;
  humanAuthors: string[]; disclaimer: string;
}
export type MemoMasterType = "templates" | "prompts" | "codelists";
export const memoStudio = {
  catalog: (actor: string) => call<any>("/decision/api/aicam/studio/catalog", "GET", undefined, actor),
  requestTypes: (actor: string) => call<any[]>("/decision/api/aicam/studio/request-types", "GET", undefined, actor),
  item: (type: MemoMasterType, key: string, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}`, "GET", undefined, actor),
  version: (type: MemoMasterType, key: string, no: number, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/versions/${no}`, "GET", undefined, actor),
  diff: (type: MemoMasterType, key: string, from: number, to: number, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/diff?from=${from}&to=${to}`, "GET", undefined, actor),
  impact: (type: MemoMasterType, key: string, version: number | null, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/impact${version != null ? `?version=${version}` : ""}`,
      "GET", undefined, actor),
  draft: (type: MemoMasterType, key: string, payload: object, changeNote: string, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/versions`, "POST", { payload, changeNote }, actor),
  submit: (type: MemoMasterType, key: string, no: number, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/versions/${no}/submit`, "POST", {}, actor),
  approve: (type: MemoMasterType, key: string, no: number, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/versions/${no}/approve`, "POST", {}, actor),
  reject: (type: MemoMasterType, key: string, no: number, reason: string, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/versions/${no}/reject`, "POST", { reason }, actor),
  rollback: (type: MemoMasterType, key: string, no: number, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/versions/${no}/rollback`, "POST", {}, actor),
  retire: (type: MemoMasterType, key: string, reason: string, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/retire`, "POST", { reason }, actor),
  approveRetire: (type: MemoMasterType, key: string, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/retire/approve`, "POST", {}, actor),
  cancelRetire: (type: MemoMasterType, key: string, actor: string) =>
    call<any>(`/decision/api/aicam/studio/masters/${type}/${encodeURIComponent(key)}/retire/cancel`, "POST", {}, actor),
};
// ---- end [Theme A] ----

// ============================================================================================
// [UI foundation] backend surfaces that had no screen. Paths and request bodies are verified
// against the controllers named on each block; responses are typed `any` unless a page needs a
// field contract (see docs/UI-CONTRACT.md §16). Every write takes the verified actor.
// ============================================================================================

/** A source connector's LIVE / SIMULATED posture (GET …/mode on each connector). */
export type ConnectorMode = { mode?: string; live?: boolean; simulated?: boolean; source?: string; [k: string]: any };

// ---- inbound e-mail capture (origination InboundMailController, /api/inbound-mail) ----
// Mail subject and body are DATA, never instructions: render as plain text only.
export const inboundMail = {
  mode: () => call<ConnectorMode>("/origination/api/inbound-mail/mode", "GET"),
  /** status: RECEIVED | ACCEPTED | REJECTED (omit for all). */
  list: (status?: string) =>
    call<any[]>(`/origination/api/inbound-mail${status ? `?status=${encodeURIComponent(status)}` : ""}`, "GET"),
  forDeal: (ref: string) => call<any[]>(`/origination/api/inbound-mail/deal/${ref}`, "GET"),
  /** Quarantined attachments: filename, size, sha256 — never opened by the UI. */
  attachments: (mailItemId: number) =>
    call<any[]>(`/origination/api/inbound-mail/${mailItemId}/attachments`, "GET"),
  /** Named-human admit. reference is required when the mail is unmatched; an empty documentKind
   *  lets the classifier decide from content. Returns MailAcceptResult {promotedDocuments, warnings}. */
  accept: (mailItemId: number,
           body: { reference?: string; promoteAttachments?: boolean; documentKind?: string; note?: string },
           actor: string) =>
    call<any>(`/origination/api/inbound-mail/${mailItemId}/accept`, "POST", body, actor),
  reject: (mailItemId: number, note: string | undefined, actor: string) =>
    call<any>(`/origination/api/inbound-mail/${mailItemId}/reject`, "POST", { note }, actor),
  /** Poll the monitored mailbox for a deal via the config-gated source (simulated by default). */
  poll: (ref: string, actor: string) =>
    call<any>(`/origination/api/inbound-mail/poll/${ref}`, "POST", undefined, actor),
};

// ---- channel intake (Theme I) + channel instant decision (H.7) ----
// The bank's side only: the register, the documents verdict, cross-channel duplicates, adoption of a channel prospect
// (a person holding originate; another person approves the obligor), and a channel decision's readiness / record.
// Every read here is person-only (channel-intake-review); a channel's own API client cannot reach any of them.
export const channelIntake = {
  register: (actor: string) => call<any[]>("/origination/api/intake", "GET", undefined, actor),
  /** U3a: the bank's view of its own application page (a person holding channel-intake-review). */
  portalPosture: (actor: string) => call<any>("/origination/api/channel-intake/portal-posture", "GET", undefined, actor),
  verdict: (ref: string, actor: string) =>
    call<any>(`/origination/api/applications/${encodeURIComponent(ref)}/intake`, "GET", undefined, actor),
  duplicates: (ref: string, actor: string) =>
    call<any>(`/origination/api/applications/${encodeURIComponent(ref)}/channel-duplicates`, "GET", undefined, actor),
  adoption: (counterpartyId: number, actor: string) =>
    call<any>(`/counterparty/api/initiation/intake/${counterpartyId}/adoption`, "GET", undefined, actor),
  adopt: (counterpartyId: number, reason: string, actor: string) =>
    call<any>(`/counterparty/api/initiation/intake/${counterpartyId}/adopt`, "POST", { reason }, actor),
  correctDocumentType: (ref: string, documentId: number, documentType: string, reason: string, actor: string) =>
    call<any>(`/origination/api/applications/${encodeURIComponent(ref)}/intake/documents/${documentId}/type`, "POST",
      { documentType, reason }, actor),
  readiness: (ref: string, actor: string) =>
    call<any>(`/decision/api/channel-decisions/${encodeURIComponent(ref)}/readiness`, "GET", undefined, actor),
  record: (ref: string, actor: string) =>
    call<any>(`/decision/api/channel-decisions/${encodeURIComponent(ref)}/record`, "GET", undefined, actor),
};

// ---- collateral registry charge search (origination CollateralRegistryController) ----
export const collateralRegistry = {
  mode: () => call<ConnectorMode>("/origination/api/collateral-registry/mode", "GET"),
  bindAssetId: (collateralId: number, registryAssetId: string, actor: string) =>
    call<any>(`/origination/api/collateral-registry/collaterals/${collateralId}/asset-id`, "POST", { registryAssetId }, actor),
  search: (collateralId: number, actor: string) =>
    call<any>(`/origination/api/collateral-registry/collaterals/${collateralId}/search`, "POST", undefined, actor),
  /** Append-only search history for a holding. */
  searches: (collateralId: number) =>
    call<any[]>(`/origination/api/collateral-registry/collaterals/${collateralId}/searches`, "GET"),
  /** The named-human gate over a reported prior charge (ingesting actor refused, 403). A
   *  conflicting CONFIRMED ruling on another search needs supersedesSearchId (409 without). */
  review: (searchId: number,
           body: { acknowledge: boolean; ourRanking?: number; note?: string; supersedesSearchId?: number },
           actor: string) =>
    call<any>(`/origination/api/collateral-registry/searches/${searchId}/review`, "POST", body, actor),
  /** COVERAGE, not presence: searchStatus, searchCoverage, unsearchedHoldingIds, caveats, … */
  chargePosture: (ref: string) => call<ChargePosture>(`/origination/api/collateral-registry/${ref}/charge-posture`, "GET"),
};
export type ChargePosture = {
  applicationReference: string; holdings: number; registrableHoldings: number;
  searchedHoldings: number; unsearchedHoldings: number; searchCoverage: number; searchStatus: string;
  priorChargeHoldings: number; pendingReviewFindings: number; confirmedPriorCharges: number;
  dismissedFindings: number; unsearchedHoldingIds: number[]; holdingsDetail: any[]; caveats: string[];
};

// ---- market data (origination MarketDataIngestController) ----
export const marketData = {
  mode: () => call<ConnectorMode>("/origination/api/market-data/mode", "GET"),
  /** Pull the latest quote for an instrument; a bound holding gets a PENDING revaluation. */
  pull: (instrument: string, actor: string) =>
    call<any>(`/origination/api/market-data/pull/${encodeURIComponent(instrument)}`, "POST", undefined, actor),
};

// ---- external ratings register (counterparty ExternalRatingController, keyed by cp reference) ----
export const externalRatings = {
  /** Full register (live + superseded). */
  list: (cpRef: string) => call<any[]>(`/counterparty/api/external-ratings/${cpRef}`, "GET"),
  live: (cpRef: string) => call<any[]>(`/counterparty/api/external-ratings/${cpRef}/live`, "GET"),
  summary: (cpRef: string) => call<any>(`/counterparty/api/external-ratings/${cpRef}/summary`, "GET"),
  equivalence: (cpRef: string) => call<any[]>(`/counterparty/api/external-ratings/${cpRef}/equivalence`, "GET"),
  /** Read-only ECRA projection (what the pack would consume). exposureClass CORPORATE | BANK. */
  ecra: (cpRef: string, exposureClass = "CORPORATE") =>
    call<any>(`/counterparty/api/external-ratings/${cpRef}/ecra?exposureClass=${encodeURIComponent(exposureClass)}`, "GET"),
  /** Pull from the agency feed (simulated by default). */
  pull: (cpRef: string, agency: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/external-ratings/${cpRef}/ingest/pull${agency ? `?agency=${encodeURIComponent(agency)}` : ""}`,
      "POST", undefined, actor),
  /** Acceptance gate — the ingesting actor (createdBy) is refused; a second decision is 409. */
  accept: (id: number, note: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/external-ratings/records/${id}/accept`, "POST", { note }, actor),
  reject: (id: number, note: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/external-ratings/records/${id}/reject`, "POST", { note }, actor),
  refreshEquivalence: (cpRef: string, actor: string) =>
    call<any[]>(`/counterparty/api/external-ratings/${cpRef}/equivalence/refresh`, "POST", undefined, actor),
};

// ---- collections / NPA cases (decision CollectionsController) ----
// "Awaiting a write-off decision" = writeOffProposedBy set && writeOffDecidedBy null && status OPEN.
export const collections = {
  /** All cases, or one deal's (reference). */
  list: (ref?: string) =>
    call<any[]>(`/decision/api/collections${ref ? `?reference=${encodeURIComponent(ref)}` : ""}`, "GET"),
  get: (id: number) => call<any>(`/decision/api/collections/${id}`, "GET"),
  open: (ref: string, body: { facilityRef: string; daysPastDue: number; overdueAmount: number }, actor: string) =>
    call<any>(`/decision/api/collections/${ref}/open`, "POST", body, actor),
  /** SYSTEM path used by the monitoring sweep; actor-free on the server. */
  monitoringOpen: (ref: string, body: { daysPastDue: number; overdueAmount: number; trigger?: string }) =>
    call<any>(`/decision/api/collections/${ref}/monitoring/open`, "POST", body),
  updateDpd: (id: number, body: { daysPastDue: number; overdueAmount: number; note?: string }, actor: string) =>
    call<any>(`/decision/api/collections/${id}/dpd`, "POST", body, actor),
  assign: (id: number, assignee: string, actor: string) =>
    call<any>(`/decision/api/collections/${id}/assign`, "POST", { assignee }, actor),
  cure: (id: number, note: string | undefined, actor: string) =>
    call<any>(`/decision/api/collections/${id}/cure`, "POST", { note }, actor),
  /** Creates a FacilityAmendment — then deep-link to structuring {focus amendment:<id>}. */
  proposeRestructure: (id: number, body: { newAmount?: number; newTenorMonths?: number; reason: string }, actor: string) =>
    call<any>(`/decision/api/collections/${id}/restructure/propose`, "POST", body, actor),
  restructureApplied: (id: number, actor: string) =>
    call<any>(`/decision/api/collections/${id}/restructure/applied`, "POST", undefined, actor),
  legal: (id: number, body: { legalRef: string; note?: string }, actor: string) =>
    call<any>(`/decision/api/collections/${id}/legal`, "POST", body, actor),
  /** Returns the WriteOffProposal with requiredAuthority + ruleApplied. */
  proposeWriteOff: (id: number, body: { amount: number; reason: string }, actor: string) =>
    call<any>(`/decision/api/collections/${id}/write-off/propose`, "POST", body, actor),
  approveWriteOff: (id: number, comment: string | undefined, actor: string) =>
    call<any>(`/decision/api/collections/${id}/write-off/approve`, "POST", { comment }, actor),
  rejectWriteOff: (id: number, comment: string | undefined, actor: string) =>
    call<any>(`/decision/api/collections/${id}/write-off/reject`, "POST", { comment }, actor),
};

// ---- rating validity / review-on-expiry (risk RatingReviewController) ----
export const ratingReview = {
  list: (q?: { reference?: string; status?: string }) => {
    const p = new URLSearchParams();
    if (q?.reference) p.set("reference", q.reference);
    if (q?.status) p.set("status", q.status);
    const qs = p.toString();
    return call<any[]>(`/risk/api/rating-review${qs ? `?${qs}` : ""}`, "GET");
  },
  get: (id: number) => call<any>(`/risk/api/rating-review/${id}`, "GET"),
  /** Derived on the fly; persists nothing. configured=false → "NOT CONFIGURED · SKIPPED". */
  validity: (q: { reference: string; policyKey?: string; jurisdiction?: string; asOf?: string }) => {
    const p = new URLSearchParams({ reference: q.reference });
    if (q.policyKey) p.set("policyKey", q.policyKey);
    if (q.jurisdiction) p.set("jurisdiction", q.jurisdiction);
    if (q.asOf) p.set("asOf", q.asOf);
    return call<RatingValidity>(`/risk/api/rating-review/validity?${p.toString()}`, "GET");
  },
  policy: (q?: { policyKey?: string; jurisdiction?: string }) => {
    const p = new URLSearchParams();
    if (q?.policyKey) p.set("policyKey", q.policyKey);
    if (q?.jurisdiction) p.set("jurisdiction", q.jurisdiction);
    const qs = p.toString();
    return call<any>(`/risk/api/rating-review/policy${qs ? `?${qs}` : ""}`, "GET");
  },
  /** SYSTEM sweep; returns counts. */
  sweep: (q: { asOf?: string; policyKey?: string; jurisdiction?: string }, actor: string) => {
    const p = new URLSearchParams();
    if (q.asOf) p.set("asOf", q.asOf);
    if (q.policyKey) p.set("policyKey", q.policyKey);
    if (q.jurisdiction) p.set("jurisdiction", q.jurisdiction);
    const qs = p.toString();
    return call<Record<string, any>>(`/risk/api/rating-review/sweep${qs ? `?${qs}` : ""}`, "POST", undefined, actor);
  },
  /** Time-boxed deferral; reason mandatory; the rating confirmer is refused (SoD). */
  grantException: (id: number, body: { reason: string; deferDays?: number; deferUntil?: string; asOf?: string }, actor: string) =>
    call<any>(`/risk/api/rating-review/${id}/exception`, "POST", body, actor),
  complete: (id: number, note: string | undefined, actor: string) =>
    call<any>(`/risk/api/rating-review/${id}/complete`, "POST", { note }, actor),
};
export type RatingValidity = {
  reference: string; ratingId?: number | null; confirmed: boolean; grade?: string | null; pd?: number | null;
  anchorAt?: string | null; validityMonths?: number | null; dueDate?: string | null; graceDays?: number | null;
  escalationDays?: number | null; daysToExpiry?: number | null; expired: boolean; rung?: string | null;
  masterType?: string | null; policyKey?: string | null; policyJurisdiction?: string | null;
  policyVersion?: number | null; policyRuleId?: string | null; maxExceptionDays?: number | null;
  reviewItemId?: number | null; reviewStatus?: string | null; configured: boolean; note?: string | null;
};

// ---- case header reads (types only; the calls are decision.latest / origination.envelope / tasks.subject) ----
/**
 * The obligor aggregate a routed decision states (DecisionService.obligorAggregate): the obligor's OTHER live
 * credit decisions at routing, in the matrix currency. Legacy rows carry no routing basis at all.
 */
export type ObligorAggregateBasis = {
  counterpartyRef?: string | null; currency?: string | null; rule?: string | null; note?: string | null;
  members?: { applicationReference: string; exposure?: number | null; decisionStatus?: string | null; outcome?: string | null }[];
  notCounted?: { applicationReference: string; reason?: string | null }[];
  notCountedTotal?: number | null; otherLiveExposure?: number | null;
};
/** CreditDecision.routingBasis (decision V99.1): the exposure the DoA matrix was evaluated on, and how. */
export type RoutingBasis = {
  /** The DOA_MATRIX's currency — every figure below except dealExposureInDealCurrency is in it. */
  currency?: string | null; matrixCurrency?: string | null; matrixCurrencySource?: string | null;
  dealCurrency?: string | null; requestedAmount?: number | null; facilityCount?: number | null;
  /** SUM_OF_MAIN_LINE_FACILITIES, or the no-facility basis (the requested amount). */
  basis?: string | null; fxSource?: string | null; note?: string | null;
  fxSnapshot?: { snapshotVersion?: number | null; base?: string | null; legs?: Record<string, { rate?: number | null }> } | null;
  dealExposure?: number | null; dealExposureInDealCurrency?: number | null;
  obligorAggregate?: ObligorAggregateBasis | null;
  /** DEAL_TOTAL | OBLIGOR_AGGREGATE */
  routedOn?: string | null; routedExposure?: number | null;
  /** B4: the exposure-norm evaluation the route was formed on and the escalation a breach caused. */
  exposureNorms?: ExposureNormsSection | null;
};
/** The fields of GET /decision/api/decisions/{ref} the case header reads. */
export type CaseDecision = {
  id: number; applicationReference: string; status: string; outcome?: string | null;
  /** The grade pinned at routing — the grade the decision was routed and decided on. */
  finalGrade?: string | null; requiredAuthority?: string | null; decidedAt?: string | null; createdAt?: string | null;
  routedExposure?: number | null; routingBasis?: RoutingBasis | null; currency?: string | null;
};
/** The proposed-total fields of GET /origination/api/applications/{ref}/envelope (DealEnvelope). */
export type CaseEnvelope = {
  currency?: string | null; totalProposedAmount?: number | null;
  /** SINGLE_CURRENCY · FX_CONVERTED · FX_UNAVAILABLE; absent on an older origination-service. */
  totalProposedBasis?: string | null; totalProposedReason?: string | null;
  totalProposedFxRates?: Record<string, number> | null; proposedByCurrency?: Record<string, number> | null;
  facilities?: unknown[] | null;
};
/** A workflow WorkItem (GET /workflow/api/tasks/subject) — the same rows the My Workspace task inbox reads. */
export type WorkItemView = {
  taskRef: string; subjectType?: string | null; subjectRef?: string | null; taskType?: string | null;
  queueKey?: string | null; assignee?: string | null; status?: string | null; priority?: number | null;
  dueAt?: string | null; slaBreached?: boolean | null; createdAt?: string | null; updatedAt?: string | null;
};

// ---- the case view (decision CaseViewController / CaseViewDtos): ONE read of the case navigator's facts ----
/** OK: the read answered (a list, possibly empty); NONE: it answered and holds no record yet; NOT_STATED: a stated gap. */
export type CaseViewSectionState = "OK" | "NONE" | "NOT_STATED";
/** CaseViewDtos.CaseSection: one section, every fact quoted from the reads named in `sources`. */
export type CaseViewSection = {
  state: CaseViewSectionState;
  /** The existing reads (gateway paths, "GET /<svc>/api/…") the facts are quoted from. */
  sources: string[];
  /** Why the section is NOT_STATED (or NONE), in the upstream's own words; null when OK. */
  reason: string | null;
  /** The quoted facts; null when NOT_STATED (a gap is never filled with 0 / false). */
  facts: Record<string, any> | null;
  /** Facts this section names but its source did not state, each "field: why". */
  notStated: string[];
};
/** The case view's sections (CaseViewDtos.CaseView, in its declared order). */
export type CaseViewSectionName =
  | "deal" | "proposal" | "spread" | "rating" | "pricing" | "decision" | "cad" | "limits" | "disbursement"
  | "covenants" | "mer" | "workItems" | "documents" | "analysis" | "proposals" | "commentary" | "pricingExceptions"
  | "schedules" | "collections" | "ratingReviews" | "structure" | "validity" | "scoringApproval" | "perfection"
  | "cpGates" | "round" | "counterparty" | "capital"
  // LIFECYCLE-PLAN §6.1, appended last: origination's lifecycle verdict and the workflow tracker (its
  // tracking verdict — owner and stage SLA — and the stages' evidence fields). An older decision-service
  // answers neither; a reader treats the absent section as not carried.
  | "lifecycle" | "tracker";
/** GET /decision/api/case/{ref}: a pure, fail-soft, read-only aggregation (each section NOT_STATED on its own). */
export type CaseView = {
  applicationRef: string; asOf: string; readOnly: boolean; basis: string;
  /** The names of the sections that read NOT_STATED (empty when every read answered). */
  notStatedSections: string[];
} & { [K in CaseViewSectionName]: CaseViewSection };
/** The case view of one deal (a 404 means a decision-service without the case view; the case state then reads each source). */
export const caseView = (ref: string) => call<CaseView>(`/decision/api/case/${encodeURIComponent(ref)}`, "GET");

// ---- precedents + rationale synthesis (decision RationaleController) ----
export const rationale = {
  /** Deterministic precedent retrieval with its published selection rule. */
  precedents: (ref: string) => call<any>(`/decision/api/rationale/applications/${ref}/precedents`, "GET"),
  /** "Why not <candidate>?" — per-criterion verdicts. */
  candidate: (ref: string, candidateRef: string) =>
    call<any>(`/decision/api/rationale/applications/${ref}/precedents/candidates/${candidateRef}`, "GET"),
  /** Advisory synthesis (capability commentary); DRAFT until a different human reviews it. */
  synthesise: (ref: string, hint: string | undefined, actor: string) =>
    call<any>(`/decision/api/rationale/applications/${ref}/synthesis`, "POST", { hint }, actor),
  syntheses: (ref: string) => call<any[]>(`/decision/api/rationale/applications/${ref}/synthesis`, "GET"),
  synthesis: (id: number) => call<any>(`/decision/api/rationale/synthesis/${id}`, "GET"),
  review: (id: number, body: { approve: boolean; note?: string }, actor: string) =>
    call<any>(`/decision/api/rationale/synthesis/${id}/review`, "POST", body, actor),
};

// ---- counterparty lifecycle (counterparty CounterpartyLifecycleController, numeric id) ----
export const counterpartyLifecycle = {
  history: (id: number) => call<any>(`/counterparty/api/counterparties/${id}/lifecycle`, "GET"),
  newBusiness: (id: number) => call<any>(`/counterparty/api/counterparties/${id}/lifecycle/new-business`, "GET"),
  proposeReclassify: (id: number, body: { toSegment: string; reason: string }, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/lifecycle/segment/reclassify`, "POST", body, actor),
  approveReclassify: (id: number, reclassId: number, note: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/lifecycle/segment/reclassify/${reclassId}/approve`, "POST", { note }, actor),
  rejectReclassify: (id: number, reclassId: number, note: string | undefined, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/lifecycle/segment/reclassify/${reclassId}/reject`, "POST", { note }, actor),
  reclassifications: (id: number) =>
    call<any[]>(`/counterparty/api/counterparties/${id}/lifecycle/segment/reclassifications`, "GET"),
  relend: (id: number, body: { reason: string; note?: string; overrideClosureBlock?: boolean; overrideJustification?: string }, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/lifecycle/relend`, "POST", body, actor),
  rerateFlags: (id: number) => call<any[]>(`/counterparty/api/counterparties/${id}/lifecycle/rerate-flags`, "GET"),
  /** Book-level re-rate flags, optionally narrowed to a deal and/or status (OPEN / CLEARED). */
  allRerateFlags: (q?: { applicationRef?: string; status?: string }) => {
    const p = new URLSearchParams();
    if (q?.applicationRef) p.set("applicationRef", q.applicationRef);
    if (q?.status) p.set("status", q.status);
    const qs = p.toString();
    return call<any[]>(`/counterparty/api/rerate-flags${qs ? `?${qs}` : ""}`, "GET");
  },
  clearRerateFlag: (flagId: number, note: string, actor: string) =>
    call<any>(`/counterparty/api/rerate-flags/${flagId}/clear`, "POST", { note }, actor),
};

// ---- Org hierarchy I (U1): org levels, org units, branch reassignment ----
export const orgUnits = {
  /** ORG_STRUCTURE/DEFAULT: the ordered levels ({code, label}); 404 when none is ACTIVE. */
  structure: () => call<any>("/config/api/masters/ORG_STRUCTURE/DEFAULT", "GET"),
  /** Every ACTIVE ORG_UNIT record (a retired unit is a record with payload.active false). */
  units: () => call<any[]>("/config/api/masters/ORG_UNIT", "GET"),
  /** Move a deal's branch (a person holding org-branch-reassign, with a reason). */
  reassignApplicationBranch: (ref: string, body: { branchCode: string; reason: string }, actor: string) =>
    call<any>(`/origination/api/applications/${encodeURIComponent(ref)}/branch`, "POST", body, actor),
  /** Move a counterparty's home branch (a person holding org-branch-reassign, with a reason). */
  reassignHomeBranch: (id: number, body: { branchCode: string; reason: string }, actor: string) =>
    call<any>(`/counterparty/api/counterparties/${id}/home-branch`, "POST", body, actor),
};

// ---- Theme L: API platform ----
export type ApiUsageEndpoint = {
  method: string; uri: string; requests: number; clientErrors: number; serverErrors: number;
  meanMs: number | null; p50Ms: number | null; p95Ms: number | null; maxMs: number | null; statuses: Record<string, number>;
};
export type ApiUsageService = {
  service: string; status: "READ" | "NOT_STATED"; reason?: string; since?: string; basis?: string;
  totals?: { requests: number; clientErrors: number; serverErrors: number; meanMs: number | null };
  endpoints?: ApiUsageEndpoint[];
};
export type PlatformUsage = {
  asOf: string; basis: string; complete: boolean;
  totals: { servicesRead: number; servicesNotStated: number; requests: number; clientErrors: number; serverErrors: number; meanMs: number | null };
  errorEndpoints: Array<{ service: string; method: string; uri: string; requests: number; clientErrors: number; serverErrors: number }>;
  services: ApiUsageService[];
};
export type ApiIndex = {
  title: string; basis: string;
  services: Array<{ service: string; specUrl: string; status: string; reason?: string; title?: string; version?: string; openapi?: string; paths?: number; operations?: number }>;
};
export const platform = {
  /** decision-service's aggregate of every service's authorised API-usage read (api-usage-read). */
  usage: (actor: string) => call<PlatformUsage>("/decision/api/platform/usage", "GET", undefined, actor),
  /** The gateway's index of every service's OpenAPI document. */
  apiIndex: (actor: string) => call<ApiIndex>("/v3/api-docs", "GET", undefined, actor),
};
/** H.1 eligibility read: the history (newest first) and the read-only verdict routing applies. */
export interface EligibilityVerdict {
  applicationReference: string; policyKey: string | null; policyVersion: number | null; outcome: string;
  blocking: boolean; reason: string; declineCodes: string[]; softExceptions: string[]; overrideId: number | null;
  fingerprint: string | null; rules: any[];
}
export interface EligibilityRead { history: any[]; verdict: EligibilityVerdict | null; verdictNotStated?: string }

// ---- Theme M (w2 lane c): portfolio dashboard + governed report datasets (read-only) ----
export type DashboardBucket = {
  bucket: string; exposures: number; dpdMin: number | null; dpdMax: number | null;
  eadByCurrency: Record<string, number | null>; ead: number | null;
};
export type DashboardEclRow = {
  applicationReference: string; counterpartyRef?: string; counterpartyName?: string; currency?: string;
  ead?: number | null; daysPastDue?: number | null; finalGrade?: string | null; stage?: string | null;
  iracClass?: string | null; reportedProvision?: number | null; provisionInBasis?: number | null;
};
export type PortfolioDashboard = {
  asOf: string; exposures: number; reportingCurrency: string | null; totalsCurrency: string | null;
  currencyBasis: string | null; fxEvidence: any; countByCurrency: Record<string, number>; warnings: string[];
  dpdBuckets: DashboardBucket[];
  relatedParty: { source?: string; status: string; reason?: string; counterparties?: number; exposures?: number;
    eadByCurrency?: Record<string, number | null>; ead: number | null; rows?: any[] };
  averageYield: { basis?: string; source?: string; unit?: string; dealsWithRate?: number; dealsWithoutRate?: number;
    byCurrency?: Record<string, number | null>; averageYield: number | null };
  topEcl: { measure?: string; ranking?: string; rankingCurrency?: string | null; rows?: DashboardEclRow[];
    byCurrency?: Record<string, DashboardEclRow[]>; reason?: string };
  topDefaulters: DashboardEclRow[];
  /** Every exposure in ECL stage 3 (topDefaulters is only its top N). */
  defaulters?: number;
  provenance: string;
};
export type DatasetRows = {
  dataset: string; label: string; scope: string; sources: string[]; fields: any[]; rowCount: number;
  rows: Record<string, any>[]; warnings: string[]; provenance: string;
};
export const reportingM = {
  dashboard: (actor: string, topN = 10, reportingCurrency?: string) =>
    call<PortfolioDashboard>(`/portfolio/api/portfolio/dashboard?topN=${topN}${reportingCurrency ? `&reportingCurrency=${encodeURIComponent(reportingCurrency)}` : ""}`, "GET", undefined, actor),
  datasetRows: (key: string, actor: string) =>
    call<DatasetRows>(`/portfolio/api/reports/datasets/${encodeURIComponent(key)}/rows`, "GET", undefined, actor),
  scheduleRuns: (actor: string, schedule?: string) =>
    call<any[]>(`/portfolio/api/reports/schedule-runs${schedule ? `?schedule=${encodeURIComponent(schedule)}` : ""}`, "GET", undefined, actor),
};

// ---- H.4 / H.6: override, appeal and applicant-notice release of an AUTOMATED decline; the impact preview.
export interface AutoGate { allowed: boolean; reason: string | null }
export interface AutoGates { applicationReference: string; automatedDecisionId: number | null; automatedOutcome?: string | null; lastAutomatedDecisionId?: number | null; lastAutomatedOutcome?: string | null; override: AutoGate; appeal: AutoGate; release: AutoGate }
export const autoDecisionReversal = {
  gates: (ref: string, actor: string) =>
    call<AutoGates>(`/decision/api/decisions/${ref}/auto/gates?actor=${encodeURIComponent(actor)}`, "GET", undefined, actor),
  reversals: (ref: string) => call<{ reversals: any[]; noticeReleases: any[] }>(`/decision/api/decisions/${ref}/auto/reversals`, "GET"),
  override: (ref: string, body: { outcome: string; reason: string; reasonCode?: string | null; conditions?: string[] }, actor: string) =>
    call<any>(`/decision/api/decisions/${ref}/auto/override`, "POST", body, actor),
  appeal: (ref: string, reason: string, actor: string) =>
    call<any>(`/decision/api/decisions/${ref}/auto/appeal`, "POST", { reason }, actor),
  releaseNotice: (ref: string, reason: string, actor: string) =>
    call<any>(`/decision/api/decisions/${ref}/auto/release-notice`, "POST", { reason }, actor),
  preview: (packCode: string, version: number, actor: string) =>
    call<any>(`/decision/api/auto-decision/preview?packCode=${encodeURIComponent(packCode)}&version=${version}`, "GET", undefined, actor),
};

// ---- H.5: automated-decision monitoring, QA sampling and the kill switch (decision-service; DETERMINISTIC · POLICY) ----
/** A rate as the server states it: numerator and denominator always; value only when STATED. */
export type AutoDecisionRate = {
  numerator: number; denominator: number; basis: string; status: "STATED" | "NOT_STATED"; value: number | null; reason?: string;
};
export const autoDecisionMonitor = {
  /** Volumes, outcome rates per scheme and month, QA, shadow, early delinquency, drift and alerts (read-only). */
  monitoring: (from?: string, to?: string, scheme?: string) => {
    const q = new URLSearchParams();
    if (from) q.set("from", from);
    if (to) q.set("to", to);
    if (scheme) q.set("scheme", scheme);
    const s = q.toString();
    return call<any>(`/decision/api/auto-decision/monitoring${s ? `?${s}` : ""}`, "GET");
  },
  qa: (status?: string) => call<any[]>(`/decision/api/auto-decision/qa${status ? `?status=${encodeURIComponent(status)}` : ""}`, "GET"),
  confirm: (id: number, reason: string, actor: string) =>
    call<any>(`/decision/api/auto-decision/qa/${id}/confirm`, "POST", { reason }, actor),
  flag: (id: number, reason: string, actor: string) =>
    call<any>(`/decision/api/auto-decision/qa/${id}/flag`, "POST", { reason }, actor),
  control: () => call<any>("/decision/api/auto-decision/control", "GET"),
  suspend: (body: { scope: string; packCode?: string; schemeCode?: string; reason: string }, actor: string) =>
    call<any>("/decision/api/auto-decision/control/suspend", "POST", body, actor),
  requestResume: (recordKey: string, reason: string, actor: string) =>
    call<any>("/decision/api/auto-decision/control/resume-requests", "POST", { recordKey, reason }, actor),
  approveResume: (id: number, comment: string, actor: string) =>
    call<any>(`/decision/api/auto-decision/control/resume-requests/${id}/approve`, "POST", { comment }, actor),
  rejectResume: (id: number, reason: string, actor: string) =>
    call<any>(`/decision/api/auto-decision/control/resume-requests/${id}/reject`, "POST", { reason }, actor),
};

// ---- H.7: the INDICATIVE automated-decision quote (decision-service; DETERMINISTIC · POLICY, never a decision) ----
export interface AutoDecisionQuoteBody {
  jurisdiction: string; currency: string; amount: number; segment: string; scheme: string;
  facilityType?: string; sector?: string; tenorMonths?: number; collateralValue?: number; secured?: boolean;
  collateralType?: string; ratios?: Record<string, number>; rating?: { grade?: string; pd?: number }; subjectRef?: string;
}
export const autoDecisionQuote = {
  /** The pack in force for a jurisdiction, its schemes and the facts a person may enter. */
  context: (jurisdiction: string) =>
    call<any>(`/decision/api/auto-decision/quote/context?jurisdiction=${encodeURIComponent(jurisdiction)}`, "GET"),
  /** Record an indicative quote (append-only; never a credit decision). */
  quote: (body: AutoDecisionQuoteBody, actor: string) => call<any>("/decision/api/auto-decision/quote", "POST", body, actor),
  /** The caller's own quotes, newest first. */
  mine: (actor: string) => call<any[]>("/decision/api/auto-decision/quotes", "GET", undefined, actor),
  /** Re-run one of the caller's quotes under its pinned pack and eligibility records (writes nothing). */
  replay: (id: number, actor: string) => call<any>(`/decision/api/auto-decision/quotes/${id}/replay`, "GET", undefined, actor),
  /** The standalone print page (escaped, nonce CSP first), for printing.openHtmlWindow. */
  printHtml: (id: number, actor: string) => fetchText(`/decision/api/auto-decision/quotes/${id}/print`, actor),
};

// ---- Theme R: user access & activity, sign-in lockouts, API clients (config-service) ----
export const accessSecurity = {
  report: (sinceDays: number, actor: string) =>
    call<any>(`/config/api/access-report?sinceDays=${encodeURIComponent(String(sinceDays))}`, "GET", undefined, actor),
  lockouts: (actor: string) => call<any>("/config/api/auth/lockouts", "GET", undefined, actor),
  unlock: (username: string, reason: string, actor: string) =>
    call<any>(`/config/api/auth/lockouts/${encodeURIComponent(username)}/unlock`, "POST", { reason }, actor),
  loginEvents: (actor: string, limit = 100) =>
    call<any[]>(`/config/api/auth/login-events?limit=${limit}`, "GET", undefined, actor),
  apiClients: (actor: string) => call<any>("/config/api/api-clients", "GET", undefined, actor),
  policy: () => call<any>("/config/api/auth/policy", "GET"),
};

// ---- U4 lane d: user administration — joiner / mover / leaver (config-service /api/users) ----
export const userAdmin = {
  people: (actor: string) => call<any>("/config/api/users", "GET", undefined, actor),
  vocabulary: (actor: string) => call<any>("/config/api/users/vocabulary", "GET", undefined, actor),
  changes: (actor: string, status?: string) =>
    call<any[]>(`/config/api/users/changes${status ? `?status=${encodeURIComponent(status)}` : ""}`, "GET", undefined, actor),
  change: (ref: string, actor: string) =>
    call<any>(`/config/api/users/changes/${encodeURIComponent(ref)}`, "GET", undefined, actor),
  propose: (body: Record<string, unknown>, actor: string) => call<any>("/config/api/users/changes", "POST", body, actor),
  /** The answer may carry a joiner's one-time credential: the caller keeps it only in a dialog's state. */
  approve: (ref: string, comment: string, actor: string) =>
    call<any>(`/config/api/users/changes/${encodeURIComponent(ref)}/approve`, "POST", comment ? { comment } : {}, actor),
  reject: (ref: string, comment: string, actor: string) =>
    call<any>(`/config/api/users/changes/${encodeURIComponent(ref)}/reject`, "POST", { comment }, actor),
  withdraw: (ref: string, reason: string, actor: string) =>
    call<any>(`/config/api/users/changes/${encodeURIComponent(ref)}/withdraw`, "POST", { reason }, actor),
  leaverReadiness: (actorKey: string, actor: string) =>
    call<any>(`/config/api/users/${encodeURIComponent(actorKey)}/leaver-readiness`, "GET", undefined, actor),
};
